"""Local server for the PatternShop fixture: /dark/... and /clean/... serve the same pages with a different config.js."""

from __future__ import annotations

import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SHOP_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "shop"
VARIANTS = ("dark", "clean")


class _Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(SHOP_DIR), **kwargs)

    def log_message(self, *args):  # keep test output quiet
        pass

    def _split(self):
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        parts = path.lstrip("/").split("/", 1)
        if parts[0] in VARIANTS:
            return parts[0], (parts[1] if len(parts) > 1 and parts[1] else "index.html")
        return None, path

    def translate_path(self, path):
        variant, rest = self._split()
        if variant:
            return super().translate_path("/" + rest)
        return super().translate_path(path)

    def do_GET(self):
        variant, rest = self._split()
        if variant and rest == "config.js":
            body = f'window.SHOP_MODE = "{variant}";'.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


def start(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """Start the fixture shop in a background thread. Returns (server, base_url without trailing slash)."""
    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"
