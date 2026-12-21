#!/usr/bin/env python3
import argparse, gzip, ipaddress, json, re, sys, time, socket, zlib
from http.client import HTTPException
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from html.parser import HTMLParser

OUTDIR = Path('/app/data/bgp')
HEADERS = {
    'User-Agent': 'IP-Tools-Telegram-Bot/0.1.11 (+https://github.com/shui1iao/IP-Tools-Telegram-Bot)',
    'Accept': 'image/svg+xml,text/html;q=0.8,*/*;q=0.5',
    'Accept-Encoding': 'gzip, deflate',
    'Referer': 'https://bgp.tools/',
}

class TextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts=[]
    def handle_data(self, data):
        if data and data.strip(): self.parts.append(data.strip())
    def text(self): return '\n'.join(self.parts)

def resolve_target(s):
    raw = s.strip()
    m = re.search(r'(\d{1,3}(?:\.\d{1,3}){3})', raw)
    if m:
        try:
            return ipaddress.IPv4Address(m.group(1)), None
        except Exception:
            raise SystemExit('ERROR: invalid IPv4')

    # Treat as domain/hostname: strip scheme/path/port and resolve A records.
    host = re.sub(r'^[a-zA-Z][a-zA-Z0-9+.-]*://', '', raw).split('/')[0].split('?')[0].strip('[]')
    if '@' in host:
        host = host.rsplit('@', 1)[-1]
    if ':' in host and host.count(':') == 1:
        host = host.rsplit(':', 1)[0]
    host = host.strip().rstrip('.')
    if not host or not re.match(r'^[A-Za-z0-9.-]+$', host):
        raise SystemExit('ERROR: no IPv4 or valid domain found')

    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise SystemExit(f'ERROR: failed to resolve domain {host}: {e}')
    ips = []
    for info in infos:
        addr = info[4][0]
        if addr not in ips:
            ips.append(addr)
    if not ips:
        raise SystemExit(f'ERROR: no IPv4 A record found for {host}')
    return ipaddress.IPv4Address(ips[0]), host

def dns_prefixes(ip):
    # Prefer real visible prefixes from bgp.tools search, sorted by highest visibility.
    # Tie-breaker: more-specific first, then bgp.tools row order. Blind /24 can be wrong.
    real = search_prefixes(ip)
    if real:
        return [net for net, _visibility, _asn in real]
    p24 = ipaddress.IPv4Network(f'{ip}/24', strict=False)
    p23 = ipaddress.IPv4Network(f'{ip}/23', strict=False)
    res=[p24]
    if p23 != p24: res.append(p23)
    return res


def search_prefixes(ip, *, retry=False):
    url=f'https://bgp.tools/search?q={ip}'
    if retry:
        html, _ = fetch_retry(url)
    else:
        try:
            html,_=fetch(url)
        except Exception:
            return []
    rows=[]
    text=html.decode('utf-8','ignore')
    visibility_rank={'high': 3, 'medium': 2, 'low': 1}
    seen=set()
    for rm in re.finditer(r'<tr\b[^>]*>(.*?)</tr>', text, re.I | re.S):
        row=rm.group(1)
        pm=re.search(r'/prefix/(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})', row)
        if not pm:
            continue
        try:
            net=ipaddress.IPv4Network(pm.group(1), strict=False)
        except Exception:
            continue
        if ip not in net or net in seen:
            continue
        seen.add(net)
        am=re.search(r'/as/(\d+)', row, re.I)
        asn=f'AS{am.group(1)}' if am else ''
        cells=re.findall(r'<td\b[^>]*>(.*?)</td>', row, re.I | re.S)
        cell_text=[re.sub(r'<[^>]+>', ' ', c).strip() for c in cells]
        visibility=''
        for c in reversed(cell_text):
            lc=re.sub(r'\s+', ' ', c).strip().lower()
            if lc in visibility_rank:
                visibility=lc
                break
        rows.append((net, visibility, asn, visibility_rank.get(visibility, 0), len(rows)))
    # bgp.tools search may show route objects (e.g. RADB) without /prefix links or
    # visibility cells. Include those containing prefixes so /21-/16 announcements
    # are not missed when the visibility table is absent/noisy.
    for m in re.finditer(r'\b(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})\b', text):
        try:
            net=ipaddress.IPv4Network(m.group(1), strict=False)
        except Exception:
            continue
        if ip not in net or net in seen:
            continue
        seen.add(net)
        # Unknown visibility ranks below explicit High/Medium/Low rows, but above blind fallback.
        rows.append((net, 'unknown', '', 0, len(rows)))
    rows.sort(key=lambda x: (x[3], x[0].prefixlen, -x[4]), reverse=True)
    return [(net, visibility, asn) for net, visibility, asn, _rank, _idx in rows]

def fetch(url, timeout=20, *, headers=HEADERS):
    req=Request(url, headers=headers)
    with urlopen(req, timeout=timeout) as r:
        data = r.read()
        enc = (r.headers.get('content-encoding') or '').lower()
        if enc == 'gzip':
            data = gzip.decompress(data)
        elif enc == 'deflate':
            try:
                data = zlib.decompress(data)
            except zlib.error:
                data = zlib.decompress(data, -zlib.MAX_WBITS)
        return data, r.headers.get('content-type','')

class BgpError(Exception):
    pass


def fetch_retry(url, *, headers=HEADERS):
    # At most two attempts; don't keep hitting a throttled endpoint.
    for attempt in range(2):
        try:
            return fetch(url, timeout=6, headers=headers)
        except HTTPError as e:
            e.close()
            if e.code == 429:
                raise BgpError('请求受到限流（HTTP 429）') from e
            if e.code == 404:
                raise BgpError('未找到资源（HTTP 404）') from e
            if attempt or e.code not in (408, 500, 502, 503, 504) or e.headers.get('Retry-After'):
                raise BgpError(f'返回 HTTP {e.code}') from e
        except (OSError, HTTPException, zlib.error, EOFError) as e:
            if attempt:
                cause = getattr(e, 'reason', e)
                raise BgpError('请求超时' if isinstance(cause, TimeoutError) else '网络请求失败') from e
        time.sleep(0.6)


def prefixes(ip):
    selected = None
    headers = {'User-Agent': HEADERS['User-Agent'], 'Accept': 'application/json'}
    try:
        raw, _ = fetch_retry(f'https://stat.ripe.net/data/network-info/data.json?resource={ip}', headers=headers)
        result = json.loads(raw)
        if result.get('status') != 'ok':
            raise BgpError('查询未成功')
        prefix = result['data']['prefix']
        if prefix is None:
            primary = '未查到已公告的路由前缀'
        else:
            if not isinstance(prefix, str) or '/' not in prefix:
                raise ValueError('invalid prefix')
            net = ipaddress.IPv4Network(prefix)
            if ip not in net or not net.prefixlen:
                raise ValueError('unrelated prefix')
            selected = net
    except BgpError as e:
        primary = str(e)
    except (ValueError, KeyError, TypeError, AttributeError):
        primary = '返回的前缀数据无效'

    if selected is not None:
        # Only resume the search after a placeholder or a missing graph.
        yield selected
    try:
        rows = search_prefixes(ip, retry=True)
    except BgpError as e:
        if selected is not None:
            return  # Keep the actual path error rather than blaming prefix discovery.
        backup = str(e)
    else:
        visible = [net for net, vis, _ in rows if net.prefixlen and vis in ('high', 'medium', 'low')]
        if selected is not None:
            # Do not substitute a broader registry entry for a known route.
            yield from [net for net in visible if net != selected][:2]
            return
        candidates = visible or [net for net, _, _ in rows if net.prefixlen]
        if candidates:
            yield from candidates[:3]
            return
        backup = '未找到匹配的前缀'
    raise BgpError(f'无法确认 BGP 路由前缀：RIPEstat {primary}；bgp.tools {backup}。')


def placeholder(svg: bytes):
    txt = svg[:20000].decode('utf-8', 'ignore')
    return 'Not_Visible' in txt and 'in_DFZ' in txt


def svg_document(data: bytes, content_type=''):
    head = data[:4096].lstrip().lower()
    ctype = (content_type or '').lower()
    return b'<svg' in head and ('svg' in ctype or head.startswith((b'<?xml', b'<svg', b'<!doctype svg')))


TELEGRAM_SAFE_DIM_SUM = 9600
TELEGRAM_MAX_ASPECT_RATIO = 20.0


def _parse_svg_length(value):
    if not value:
        return None
    m = re.match(r'^\s*([0-9]+(?:\.[0-9]+)?)', str(value))
    if not m:
        return None
    val = float(m.group(1))
    return val if val > 0 else None


def svg_target_width(svg_path: Path, default_width: int = 2400, max_dim_sum: int = TELEGRAM_SAFE_DIM_SUM) -> int:
    try:
        root = ET.fromstring(svg_path.read_bytes())
        w = h = None
        vb = root.attrib.get('viewBox')
        if vb:
            parts = [float(x) for x in re.split(r'[\s,]+', vb.strip()) if x]
            if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
                w, h = parts[2], parts[3]
        if not (w and h):
            w = _parse_svg_length(root.attrib.get('width'))
            h = _parse_svg_length(root.attrib.get('height'))
        if w and h:
            ratio = h / w
            if default_width * (1.0 + ratio) > max_dim_sum:
                return max(200, int(max_dim_sum / (1.0 + ratio)))
    except Exception:
        pass
    return default_width


def svg_to_png(svg_path: Path, png_path: Path):
    # Try every available renderer. A single sharp/cairosvg failure must not
    # prevent the bundled librsvg fallback from producing the BGP image.
    import subprocess, shutil

    errors = []
    target_width = svg_target_width(svg_path)

    def valid_output():
        return png_path.is_file() and png_path.stat().st_size > 0

    def reset_output():
        try:
            png_path.unlink()
        except FileNotFoundError:
            pass

    try:
        import cairosvg
        reset_output()
        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=target_width)
        if valid_output():
            return
        raise RuntimeError('converter produced an empty PNG')
    except Exception as e:
        errors.append(f'cairosvg: {e}')
        reset_output()

    node_converter = Path(__file__).with_name('svg_to_png.js')
    if node_converter.exists() and shutil.which('node'):
        try:
            subprocess.check_call(['node', str(node_converter), str(svg_path), str(png_path), str(target_width)])
            if valid_output():
                return
            raise RuntimeError('converter produced an empty PNG')
        except Exception as e:
            errors.append(f'sharp: {e}')
            reset_output()

    if shutil.which('rsvg-convert'):
        try:
            subprocess.check_call(['rsvg-convert', '-w', str(target_width), '-f', 'png',
                                   '-o', str(png_path), str(svg_path)])
            if valid_output():
                return
            raise RuntimeError('converter produced an empty PNG')
        except Exception as e:
            errors.append(f'librsvg: {e}')
            reset_output()

    if shutil.which('magick'):
        try:
            subprocess.check_call(['magick', '-density', '300', str(svg_path),
                                   '-resize', f'{target_width}x>', str(png_path)])
            if valid_output():
                return
            raise RuntimeError('converter produced an empty PNG')
        except Exception as e:
            errors.append(f'imagemagick: {e}')
            reset_output()

    detail = '; '.join(errors) if errors else 'no converter executable found'
    raise RuntimeError(f'failed to convert SVG to PNG: {detail}')

def fetch_bgp(ip, domain=None, outdir=OUTDIR):
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        return fetch_paths(ip, domain, outdir, prefixes(ip))
    except BgpError as e:
        print(f'NONE\nREASON={e}')
        return 3


def fetch_paths(ip, domain, outdir, networks):
    failures = []
    for net in networks:
        pfx=str(net)
        urlip=pfx.replace('/','_')
        url=f'https://bgp.tools/pathimg/rt-{urlip}'
        try:
            data, ctype = fetch_retry(url)
        except BgpError as e:
            failures.append(f'{pfx} {e}')
            if isinstance(e.__cause__, HTTPError) and e.__cause__.code == 404:
                continue
            break
        if placeholder(data):
            failures.append(f'{pfx} 暂无可见的 BGP 路径')
            continue
        if not svg_document(data, ctype):
            failures.append(f'{pfx} 返回的不是 SVG 路径图')
            break
        stamp=int(time.time())
        base=f'bgp-{str(net).replace("/","_")}-{stamp}'
        svg=outdir/(base+'.svg')
        png=outdir/(base+'.png')
        target_safe=re.sub(r'[^A-Za-z0-9_.-]+', '_', str(domain or ip)).strip('_') or 'target'
        latest=outdir/(f'latest-{target_safe}.png')
        svg.write_bytes(data)
        try:
            svg_to_png(svg, png)
        except RuntimeError:
            print(f'NONE\nREASON=已取到 {pfx} 的 BGP 图，但转换 PNG 失败。')
            return 3
        latest.write_bytes(png.read_bytes())
        try: svg.unlink()
        except Exception: pass
        print(f'OK\nTARGET={domain or ip}\nIP={ip}\nPREFIX={pfx}\nPNG={png}\nLATEST={latest}\nURL=https://bgp.tools/prefix/{pfx}')
        return 0
    print('NONE\nREASON=bgp.tools 取图失败：' + '；'.join(failures) + '。')
    return 3

def tld(domain):
    parts=domain.split('.')
    return '.'.join(parts[-2:]) if len(parts)>=2 else domain

def fetch_dns(ip, domain=None):
    for net in dns_prefixes(ip):
        pfx=str(net)
        url=f'https://bgp.tools/prefix/{pfx}#dns'
        try:
            html,_=fetch(url)
        except Exception:
            continue
        parser=TextParser(); parser.feed(html.decode('utf-8','ignore'))
        text=parser.text()
        rows=re.findall(r'(\d{1,3}(?:\.\d{1,3}){3})\s+([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})', text)
        counts={}
        for _,d in rows: counts[tld(d)]=counts.get(tld(d),0)+1
        lines=[f'{a}\t{d}' for a,d in rows if counts.get(tld(d),0)<=2]
        if lines:
            print('OK_DNS')
            print(f'TARGET={domain or ip}\nIP={ip}\nPREFIX={pfx}\nURL={url}')
            print('DNS_LINES_BEGIN')
            print('\n'.join(lines[:80]))
            print('DNS_LINES_END')
            return 0
    print(f'NONE_DNS\nTARGET={domain or ip}\nIP={ip}\nREASON=no DNS records found')
    return 3

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--dns', action='store_true')
    ap.add_argument('--outdir', default=str(OUTDIR), help='directory for generated BGP images')
    ap.add_argument('ip')
    args=ap.parse_args()
    ip, domain = resolve_target(args.ip)
    return fetch_dns(ip, domain) if args.dns else fetch_bgp(ip, domain, Path(args.outdir))

if __name__ == '__main__':
    raise SystemExit(main())
