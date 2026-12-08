"""A small read-only HTTP server: the static web app plus a JSON API."""

from __future__ import annotations

import gzip
import json
import mimetypes
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .store import Store

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

CSP = (
    "default-src 'self'; img-src 'self' data: https: http:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'"
)


class App:
    """Everything the HTTP handler needs, so tests can build one without sockets or threads."""

    def __init__(
        self,
        store: Store,
        *,
        demo: bool,
        observer: tuple[float, float, float] | None,
        tile_url: str,
        tile_attribution: str,
        tracker=None,
        web_dir: str = WEB_DIR,
    ):
        self.store = store
        self.demo = demo
        self.observer = observer
        self.tile_url = tile_url
        self.tile_attribution = tile_attribution
        self.tracker = tracker
        self.web_dir = web_dir

    def route(self, path: str, query: dict[str, list[str]]) -> tuple[int, Any]:
        q = {k: v[0] for k, v in query.items()}
        if path == "/api/config":
            return 200, {
                "version": __version__,
                "demo": self.demo,
                "tiles": self.tile_url,
                "attribution": self.tile_attribution,
                "observer": self._observer(),
            }
        if path == "/api/state":
            return 200, {
                "now": round(time.time(), 2),
                "demo": self.demo,
                "counts": self.store.counts(),
                "sources": self.store.source_status,
                "objects": self.store.objects(),
            }
        if path == "/api/object":
            key = q.get("key", "")
            obj = self.store.get(key)
            if obj is None:
                return 404, {"error": "not found"}
            if obj["kind"] == "satellite" and self.tracker is not None:
                obj["ground_track"] = self.tracker.track(obj["id"])
                obj["passes"] = [p for p in self.tracker.passes if p["norad"] == obj["id"]][:5]
            return 200, obj
        if path == "/api/timeline":
            now = time.time()
            passes = []
            if self.tracker is not None:
                passes = [p for p in self.tracker.passes if p["los"] >= now][:60]
            rng = self.store.history_range()
            return 200, {
                "now": round(now, 1),
                "history": None if rng is None else [round(rng[0]), round(rng[1])],
                "activity": self.store.activity(),
                "passes": passes,
            }
        if path == "/api/replay":
            try:
                t = float(q.get("t", ""))
            except ValueError:
                return 400, {"error": "t must be a unix time"}
            frame = self.store.frame_at(t)
            return (200, frame) if frame else (404, {"error": "no history yet"})
        if path == "/healthz":
            return 200, {"ok": True, "version": __version__}
        return 404, {"error": "not found"}

    def _observer(self) -> dict[str, float] | None:
        if not self.observer:
            return None
        return {"lat": self.observer[0], "lon": self.observer[1], "alt_m": round(self.observer[2] * 1000)}

    def static_path(self, path: str) -> str | None:
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.realpath(os.path.join(self.web_dir, path.lstrip("/")))
        root = os.path.realpath(self.web_dir)
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return None
        return full


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "skyfold"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet by default
            pass

        def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
            gz = (
                "gzip" in self.headers.get("Accept-Encoding", "")
                and len(body) > 1024
                and (ctype.startswith(("application/json", "text/", "application/javascript")))
            )
            if gz:
                body = gzip.compress(body, 5)
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            if gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):  # noqa: N802
            self.do_GET()

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            if u.path.startswith("/api/") or u.path == "/healthz":
                try:
                    status, payload = app.route(u.path, parse_qs(u.query))
                except Exception as e:  # noqa: BLE001
                    status, payload = 500, {"error": str(e)}
                body = json.dumps(payload, separators=(",", ":"), allow_nan=False, default=str).encode()
                self._send(status, body, "application/json; charset=utf-8")
                return
            full = app.static_path(u.path)
            if full is None:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype == "application/javascript":
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                body = f.read()
            cache = "public, max-age=86400" if "/vendor/" in full else "no-cache"
            self._send(200, body, ctype, cache)

    return Handler


def serve(app: App, host: str, port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
    return httpd
