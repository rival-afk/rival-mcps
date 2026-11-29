"""Smoke-тесты htcp и browcp: локальный HTTP-сервер и headless-браузер.

Запуск: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_module(name: str, relative_path: str):
    path = os.path.join(ROOT, relative_path)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class EchoHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = json.dumps({"method": "GET", "path": self.path, "headers": dict(self.headers)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", "sid=abc123; Path=/")
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        payload = json.dumps(
            {"method": "POST", "content_type": self.headers.get("Content-Type"), "body": raw.decode()}
        ).encode()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class HtcpTests(unittest.TestCase):
    def test_request_headers_cookies_and_state(self):
        h = load_module("htcp_test_server", os.path.join("htcp", "server.py"))
        server = HTTPServer(("127.0.0.1", free_port()), EchoHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        async def run():
            try:
                get_result = await h.http_get(base + "/hello?x=1")
                self.assertIn('"status": "200 OK"', get_result)
                self.assertIn('"body"', get_result)

                cookies = h.http_get_cookies(base)
                self.assertIn("sid", cookies)
                self.assertIn("abc123", cookies)

                post_result = await h.http_post(base + "/api", json_body={"a": 1}, headers={"X-Test": "yes"})
                self.assertIn('"status": "201 Created"', post_result)
                self.assertIn('application/json', post_result)

                h.http_set_headers({"Authorization": "Bearer token"})
                self.assertIn("Bearer token", h.http_default_headers())

                with tempfile.TemporaryDirectory() as tmp:
                    session = os.path.join(tmp, "session.json")
                    saved = h.http_save_state(session)
                    self.assertIn("сессия сохранена", saved)
                    h.http_clear_cookies()
                    self.assertEqual(h.http_get_cookies(), "[]")
                    loaded = h.http_load_state(session)
                    self.assertIn("сессия загружена", loaded)
                    self.assertIn("sid", h.http_get_cookies())
                    self.assertIn("Bearer token", h.http_default_headers())
            finally:
                await h.STATE.client.aclose()
                server.shutdown()
                server.server_close()

        asyncio.run(run())


class BrowcpTests(unittest.TestCase):
    def test_browser_launch_dom_click_screenshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["BROWSECP_PROFILE_DIR"] = os.path.join(tmp, "profile")
            os.environ["BROWSECP_SCREENSHOTS_DIR"] = os.path.join(tmp, "screenshots")
            b = load_module("browcp_test_server", os.path.join("browcp", "server.py"))
            b.PROFILE_DIR = os.path.join(tmp, "profile")
            b.SCREENSHOTS_DIR = os.path.join(tmp, "screenshots")

            if not b.find_browser():
                self.skipTest("Chrome/Chromium/Edge не найден")

            html = (
                "<html><head><title>Smoke</title></head><body>"
                "<h1 id='title'>Hello MCP</h1>"
                "<button id='btn' onclick='document.getElementById(\"title\").textContent=\"Clicked\"'>Go</button>"
                "</body></html>"
            )

            async def run():
                try:
                    launched = await b.browser_launch(headless=True, cdp_port=free_port())
                    self.assertIn("подключён", launched)
                    page = "data:text/html," + html
                    self.assertIn('"title": "Smoke"', await b.browser_navigate(page))
                    self.assertEqual(await b.browser_dom("h1"), "Hello MCP")
                    self.assertIn('"found": 1', await b.browser_query("button"))
                    self.assertIn("клик выполнен", await b.browser_click("#btn"))
                    self.assertEqual(await b.browser_dom("h1"), "Clicked")
                    self.assertEqual(await b.browser_evaluate("() => document.title"), "Smoke")
                    shot = await b.browser_screenshot()
                    shot_path = shot.splitlines()[0].split(": ", 1)[1]
                    self.assertTrue(os.path.isfile(shot_path))
                    self.assertIn('"tab": 0', await b.browser_tabs())
                finally:
                    await b.browser_close()

            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
