#!/usr/bin/env python3
"""Take README screenshots and the demo GIF frames from a running skyfold (demo mode).

Talks to a headless Chrome over the DevTools protocol with a tiny built-in WebSocket client,
so it needs nothing beyond the Python standard library and a Chrome/Chromium binary or the
``zenika/alpine-chrome`` Docker image.

    python3 scripts/shoot.py --url http://127.0.0.1:8080 --out docs --cdp 127.0.0.1:9222
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import struct
import time
import urllib.request


class CDP:
    def __init__(self, ws_url: str):
        assert ws_url.startswith("ws://")
        hostport, _, path = ws_url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        resp = b""
        while b"\r\n\r\n" not in resp:
            resp += self.sock.recv(1)
        if b" 101 " not in resp.split(b"\r\n", 1)[0]:
            raise RuntimeError(resp.decode(errors="replace"))
        self.next_id = 0

    def _send(self, text: str) -> None:
        data = text.encode()
        head = bytearray([0x81])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(bytes(head) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("closed")
            buf += chunk
        return bytes(buf)

    def _recv(self) -> str:
        msg = bytearray()
        while True:
            b0, b1 = self._exact(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exact(8))[0]
            msg += self._exact(n)
            if b0 & 0x80:
                return msg.decode()

    def call(self, method: str, **params):
        self.next_id += 1
        mid = self.next_id
        self._send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            m = json.loads(self._recv())
            if m.get("id") == mid:
                if "error" in m:
                    raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})


def open_page(cdp_addr: str) -> CDP:
    req = urllib.request.Request(f"http://{cdp_addr}/json/new?about:blank", method="PUT")
    tab = json.load(urllib.request.urlopen(req, timeout=10))
    return CDP(tab["webSocketDebuggerUrl"])


def shot(
    c: CDP, url: str, w: int, h: int, path: str, mobile: bool = False, wait: float = 10.0, landscape: bool = False
) -> None:
    c.call(
        "Emulation.setDeviceMetricsOverride",
        width=w,
        height=h,
        deviceScaleFactor=2 if mobile else 1,
        mobile=mobile,
        screenOrientation={
            "type": "landscapePrimary" if landscape else "portraitPrimary",
            "angle": 90 if landscape else 0,
        },
    )
    c.call("Emulation.setTouchEmulationEnabled", enabled=mobile)
    c.call("Page.navigate", url=url)
    time.sleep(wait)
    data = c.call("Page.captureScreenshot", format="png")["data"]
    with open(path, "wb") as f:
        f.write(base64.b64decode(data))
    print("wrote", path)


def check_overflow(c: CDP) -> dict:
    expr = (
        "JSON.stringify({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,"
        " small: [...document.querySelectorAll('button, .row, input')]"
        ".filter(e => {const r = e.getBoundingClientRect(); return r.width > 0 && r.height < 44;})"
        ".map(e => e.className || e.id).slice(0, 10)})"
    )
    return json.loads(c.call("Runtime.evaluate", expression=expr, returnByValue=True)["result"]["value"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--cdp", default="127.0.0.1:9222")
    ap.add_argument("--out", default="docs")
    ap.add_argument("--frames", type=int, default=0, help="also capture N GIF frames, 1 s apart")
    ap.add_argument("--check", action="store_true", help="report horizontal overflow at common widths")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    c = open_page(a.cdp)
    c.call("Page.enable")
    if a.check:
        for w, h in [
            (320, 640),
            (360, 780),
            (390, 844),
            (768, 1024),
            (1024, 768),
            (1440, 900),
            (1920, 1080),
            (844, 390),
            (667, 375),
        ]:
            mobile = w < 1000
            shot(
                c,
                a.url + "/?panel=open",
                w,
                h,
                os.path.join(a.out, f"check_{w}x{h}.png"),
                mobile=mobile,
                wait=4,
                landscape=w > h and mobile,
            )
            print(w, h, check_overflow(c))
        return
    shot(c, a.url + "/?theme=dark&select=first-aircraft", 1440, 900, os.path.join(a.out, "screenshot-dark.png"))
    shot(
        c,
        a.url + "/?theme=light&select=highest-satellite&zoom=4",
        1440,
        900,
        os.path.join(a.out, "screenshot-light.png"),
    )
    shot(c, a.url + "/?theme=dark", 390, 844, os.path.join(a.out, "screenshot-mobile.png"), mobile=True)
    if a.frames:
        c.call("Emulation.setDeviceMetricsOverride", width=1200, height=720, deviceScaleFactor=1, mobile=False)
        c.call("Page.navigate", url=a.url + "/?theme=dark&zoom=10")
        time.sleep(6)
        fdir = os.path.join(a.out, "frames")
        os.makedirs(fdir, exist_ok=True)
        for i in range(a.frames):
            data = c.call("Page.captureScreenshot", format="png")["data"]
            with open(os.path.join(fdir, f"f{i:03d}.png"), "wb") as f:
                f.write(base64.b64decode(data))
            time.sleep(1.0)
        print("wrote", a.frames, "frames to", fdir)


if __name__ == "__main__":
    main()
