#!/usr/bin/env python3
"""PoolSentinel dashboard server (stdlib only).

  python3 app.py            # http://127.0.0.1:8765
Serves docs/index.html, GET /api/latest (last scan), POST /api/scan (live).
The API key stays server-side in .env; it is never sent to the browser.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sentinel import LATEST, CoinGecko, load_key, scan

ROOT = Path(__file__).resolve().parent


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (ROOT / "docs" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/latest":
            if LATEST.exists():
                self._send(200, LATEST.read_bytes())
            else:
                self._send(404, json.dumps({"error": "no scan yet — POST /api/scan"}))
        elif self.path == "/snapshot.json":
            snap = ROOT / "docs" / "snapshot.json"
            self._send(200 if snap.exists() else 404,
                       snap.read_bytes() if snap.exists() else b"{}")
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if self.path == "/api/scan":
            result = scan(CoinGecko(load_key()), limit=16)
            self._send(200, json.dumps({k: v for k, v in result.items()
                                        if not k.startswith("_")}))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print("PoolSentinel dashboard: http://127.0.0.1:8765  (Data by CoinGecko API)")
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
