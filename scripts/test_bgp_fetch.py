#!/usr/bin/env python3
import contextlib
import importlib.util
import io
import ipaddress
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = Path(__file__).with_name('bgp_fetch.py')
SPEC = importlib.util.spec_from_file_location('bgp_fetch', MODULE_PATH)
bgp_fetch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bgp_fetch)


class RouteLookupTests(unittest.TestCase):
    ripe = (b'{"status":"ok","data":{"prefix":"151.101.0.0/22"}}', 'application/json')
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'image/svg+xml')
    missing = (b'<svg>Not_Visible in_DFZ</svg>', 'image/svg+xml')
    search = (b'<tr><td><a href="/prefix/151.101.0.0/22">route</a></td><td>High</td></tr>'
              b'<tr><td><a href="/prefix/151.101.1.0/24">route</a></td><td>Medium</td></tr>'
              b'<p>151.101.0.0/16</p>', 'text/html')

    def run_lookup(self, *responses):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(output), \
             mock.patch.object(bgp_fetch.time, 'sleep'), \
             mock.patch.object(bgp_fetch, 'fetch', side_effect=responses) as fetch, \
             mock.patch.object(bgp_fetch, 'svg_to_png', side_effect=lambda src, dst: dst.write_bytes(b'png')):
            rc = bgp_fetch.fetch_bgp(ipaddress.IPv4Address('151.101.1.69'), outdir=Path(tmp))
        return rc, output.getvalue(), [call.args[0] for call in fetch.call_args_list]

    def test_direct_ripe_route_skips_search(self):
        rc, out, urls = self.run_lookup(self.ripe, self.svg)
        self.assertEqual(rc, 0)
        self.assertIn('PREFIX=151.101.0.0/22', out)
        self.assertEqual(urls, ['https://stat.ripe.net/data/network-info/data.json?resource=151.101.1.69',
                                'https://bgp.tools/pathimg/rt-151.101.0.0_22'])

    def test_invalid_or_unrelated_primary_uses_search(self):
        for raw in (b'bad data', b'{"status":"ok","data":{"prefix":null}}',
                    b'{"status":"ok","data":{"prefix":"8.8.8.0/24"}}'):
            with self.subTest(raw=raw):
                rc, out, urls = self.run_lookup((raw, 'application/json'), self.search, self.svg)
                self.assertEqual(rc, 0)
                self.assertIn('/search?q=', urls[1])
                self.assertIn('PREFIX=151.101.0.0/22', out)

    def test_missing_graph_tries_distinct_visible_prefix(self):
        for missing in (self.missing, bgp_fetch.HTTPError('url', 404, 'missing', {}, None)):
            with self.subTest(missing=missing):
                rc, out, urls = self.run_lookup(self.ripe, missing, self.search, self.svg)
                self.assertEqual(rc, 0)
                self.assertEqual(len(urls), 4)
                self.assertIn('PREFIX=151.101.1.0/24', out)

    def test_placeholders_do_not_fall_through_to_registry_text(self):
        rc, out, urls = self.run_lookup(self.ripe, self.missing, self.search, self.missing)
        self.assertNotEqual(rc, 0)
        self.assertIn('暂无可见', out)
        self.assertEqual(len(urls), 4)

    def test_timeout_then_search_failure_does_not_guess(self):
        rc, out, urls = self.run_lookup(TimeoutError(), TimeoutError(), (b'', 'text/html'))
        self.assertNotEqual(rc, 0)
        self.assertIn('RIPEstat 请求超时', out)
        self.assertEqual(urls[0], urls[1])
        self.assertEqual(len(urls), 3)
        self.assertNotIn('/pathimg/', ''.join(urls))

    def test_transient_path_error_retries_once(self):
        rc, _, urls = self.run_lookup(self.ripe, bgp_fetch.HTTPError('url', 503, 'busy', {}, None), self.svg)
        self.assertEqual(rc, 0)
        self.assertEqual(urls[1], urls[2])

    def test_throttle_does_not_retry(self):
        for code, headers in ((429, {}), (503, {'Retry-After': '60'})):
            with self.subTest(code=code):
                rc, out, urls = self.run_lookup(self.ripe, bgp_fetch.HTTPError('url', code, 'busy', headers, None))
                self.assertNotEqual(rc, 0)
                self.assertIn(f'HTTP {code}', out)
                self.assertEqual(len(urls), 2)


class BgpFetchTests(unittest.TestCase):
    def test_svg_document_accepts_svg_and_rejects_login_html(self):
        svg = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>'
        login = b'<!DOCTYPE html><html><head><title>Login - BGP.Tools</title></head></html>'

        self.assertTrue(bgp_fetch.svg_document(svg, 'image/svg+xml'))
        self.assertFalse(bgp_fetch.svg_document(login, 'text/html; charset=utf-8'))

    def test_fetch_bgp_rejects_html_before_conversion(self):
        target = ipaddress.IPv4Address('149.5.4.2')
        network = ipaddress.IPv4Network('149.5.4.0/24')
        login = b'<!DOCTYPE html><html><title>Login - BGP.Tools</title></html>'

        with tempfile.TemporaryDirectory() as tmpdir:
            output = io.StringIO()
            with mock.patch.object(bgp_fetch, 'prefixes', return_value=[network]), \
                 mock.patch.object(bgp_fetch, 'fetch', return_value=(login, 'text/html; charset=utf-8')), \
                 mock.patch.object(bgp_fetch, 'svg_to_png') as convert, \
                 contextlib.redirect_stdout(output):
                result = bgp_fetch.fetch_bgp(target, outdir=Path(tmpdir))

            self.assertEqual(result, 3)
            self.assertIn('NONE', output.getvalue())
            convert.assert_not_called()
            self.assertEqual(list(Path(tmpdir).iterdir()), [])

    def test_svg_to_png_falls_back_after_sharp_failure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            svg = Path(tmpdir) / 'input.svg'
            png = Path(tmpdir) / 'output.png'
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')

            def fake_check_call(command):
                if command[0] == 'node':
                    raise subprocess.CalledProcessError(1, command)
                if command[0] == 'rsvg-convert':
                    output = Path(command[command.index('-o') + 1])
                    output.write_bytes(b'\x89PNG\r\n\x1a\nrendered')
                    return 0
                raise AssertionError(f'unexpected converter: {command}')

            def fake_which(name):
                if name in {'node', 'rsvg-convert'}:
                    return f'/usr/bin/{name}'
                return None

            with mock.patch.dict(sys.modules, {'cairosvg': None}), \
                 mock.patch('shutil.which', side_effect=fake_which), \
                 mock.patch('subprocess.check_call', side_effect=fake_check_call):
                bgp_fetch.svg_to_png(svg, png)

            self.assertEqual(png.read_bytes(), b'\x89PNG\r\n\x1a\nrendered')

    def test_tall_svg_reduces_target_width_below_telegram_limit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            svg = Path(tmpdir) / 'tall.svg'
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="256pt" height="824pt" viewBox="0 0 256 824"/>')
            width = bgp_fetch.svg_target_width(svg)
            self.assertLess(width, 2400)
            self.assertLessEqual(width + width * (824 / 256), bgp_fetch.TELEGRAM_SAFE_DIM_SUM + 2)


if __name__ == '__main__':
    unittest.main()
