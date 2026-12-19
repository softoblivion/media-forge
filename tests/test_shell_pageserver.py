"""The shell's page server (shell/pageserver.py): the UI folder over HTTP on this machine.

It answers the window's first request at once (no MIME table read from the Windows registry, which pywebview's own
server does on that request), holds its port from the moment it is chosen (audit defect D4) and makes WebView2 ask
again for every file (`no-cache` with an ETag), so a page of another version is never taken from its cache.
"""

import http.client
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from media_forge.shell import main
from media_forge.shell.pageserver import PageServer


class PageServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mf_page_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ui = self.tmp / "ui"
        (self.ui / "js").mkdir(parents=True)
        (self.ui / "vendor" / "fonts").mkdir(parents=True)
        (self.ui / "index.html").write_text("<!doctype html><title>page</title>", encoding="utf-8")
        (self.ui / "js" / "api.js").write_text("export const x = 1;\n", encoding="utf-8")
        (self.ui / "vendor" / "fonts" / "Sora.woff2").write_bytes(b"wOF2font")
        (self.tmp / "secret.txt").write_text("outside", encoding="utf-8")
        self.server = PageServer(self.ui)
        self.addCleanup(self.server.stop)

    def get(self, path, host=None, headers=()):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.server.port}")
        for name, value in headers:
            conn.putheader(name, value)
        conn.endheaders()
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res, body

    def test_the_first_request_reads_no_mime_table(self):
        self.server.start(0)
        with mock.patch("mimetypes.init", side_effect=AssertionError("mimetypes.init")), \
                mock.patch("mimetypes.guess_type", side_effect=AssertionError("mimetypes.guess_type")):
            for path, kind in (("/", "text/html; charset=utf-8"), ("/js/api.js", "text/javascript; charset=utf-8"),
                               ("/vendor/fonts/Sora.woff2", "font/woff2")):
                with self.subTest(path=path):
                    res, _ = self.get(path)
                    self.assertEqual((res.status, res.getheader("Content-Type")), (200, kind))

    def test_the_port_is_held_from_the_moment_it_is_chosen(self):
        port = self.server.start(0)
        for reuse in (False, True):
            with self.subTest(reuse=reuse), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
                if reuse:
                    other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                with self.assertRaises(OSError):
                    other.bind(("127.0.0.1", port))

    def test_the_next_port_of_the_range_is_taken_when_one_is_busy(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
            busy.bind(("127.0.0.1", 0))
            first = busy.getsockname()[1]
            port = self.server.start(first, 5)
        self.assertNotEqual(port, first)
        self.assertEqual(self.server.url, f"http://127.0.0.1:{port}/")

    def test_the_page_and_its_modules_are_served_to_be_asked_for_again(self):
        self.server.start(0)
        res, body = self.get("/?mock=1")
        self.assertEqual((res.status, res.getheader("Content-Type")), (200, "text/html; charset=utf-8"))
        self.assertIn(b"<title>page</title>", body)
        res, body = self.get("/js/api.js")
        self.assertEqual(res.getheader("Cache-Control"), "no-cache")
        etag = res.getheader("ETag")
        self.assertTrue(etag)
        res, body = self.get("/js/api.js", headers=[("If-None-Match", etag)])
        self.assertEqual((res.status, body), (304, b""))

    def test_nothing_outside_the_folder_and_no_other_host(self):
        self.server.start(0)
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/js/../../secret.txt", "/missing.js"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path)[0].status, 404)
        self.assertEqual(self.get("/", host="evil.example:80")[0].status, 403)

    def test_the_shell_no_longer_probes_a_port_it_does_not_hold(self):
        self.assertFalse(hasattr(main, "pick_http_port"))


if __name__ == "__main__":
    unittest.main()
