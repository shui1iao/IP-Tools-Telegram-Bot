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
