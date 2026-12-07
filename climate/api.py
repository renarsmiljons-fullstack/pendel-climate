"""The local API the board calls. It listens on 127.0.0.1 only.

GET  /climate?range=24h|7d|30d   everything the Bedroom view shows
POST /mode    {"mode": "auto" | "manual" | "off"}
POST /boost   {"on": true} starts a 3-hour run, {"on": false} stops it

Only the board's own page may call it from a browser (CORS). The target is not settable here.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config, control
from .store import RANGES


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict | None = None):
            data = json.dumps(body).encode() if body is not None else b""
            self.send_response(code)
            self.send_header("Access-Control-Allow-Origin", config.BOARD_ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self._send(204)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path != "/climate":
                return self._send(404, {"error": "not found"})
            range_name = parse_qs(url.query).get("range", ["24h"])[0]
            if range_name not in RANGES:
                return self._send(400, {"error": f"range must be one of {', '.join(RANGES)}"})
            self._send(200, service.snapshot(range_name))

        def do_POST(self):
            path = urlparse(self.path).path
            if path not in ("/mode", "/boost"):
                return self._send(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                sent = json.loads(self.rfile.read(min(length, 1000)) or b"{}")
            except ValueError:
                sent = None
            if not isinstance(sent, dict):
                sent = {}
            if path == "/mode":
                mode = sent.get("mode")
                if mode not in control.MODES:
                    return self._send(400, {"error": f"mode must be one of {', '.join(control.MODES)}"})
                service.set_mode(mode)
                service.wake()
                return self._send(200, {"mode": mode})
            on = sent.get("on")
            if not isinstance(on, bool):
                return self._send(400, {"error": "on must be true or false"})
            if on and not service.start_run():
                return self._send(409, {"error": "a 3-hour run starts only while Auto is paused"})
            if not on:
                service.stop_run()
            service.wake()
            self._send(200, {"boost": service.snapshot()["humidifier"]["boost"]})

        def log_message(self, *args):   # no access log: it would only wear the SD card
            pass

    return Handler


def serve(service, host: str = config.API_HOST, port: int = config.API_PORT) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(service))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
