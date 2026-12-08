"""Ships from AIS-catcher (or any AIS decoder) as NMEA ``!AIVDM`` sentences or AIS-catcher JSON lines.

Input arrives over UDP (``AIS-catcher -u <host> <port>``) or a TCP stream. Each line is either a
JSON object (``AIS-catcher ... JSON on``) or an NMEA 0183 sentence, optionally with a tag block.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from ..store import Store

log = logging.getLogger("skyfold.ais")

SIXBIT_TEXT = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_ !\"#$%&'()*+,-./0123456789:;<=>?"

SHIP_TYPES = {
    30: "Fishing",
    31: "Towing",
    32: "Towing (large)",
    33: "Dredging",
    34: "Diving",
    35: "Military",
    36: "Sailing",
    37: "Pleasure craft",
    50: "Pilot",
    51: "Search and rescue",
    52: "Tug",
    53: "Port tender",
    55: "Law enforcement",
    58: "Medical",
}
NAV_STATUS = {
    0: "Under way using engine",
    1: "At anchor",
    2: "Not under command",
    3: "Restricted manoeuvrability",
    4: "Constrained by draught",
    5: "Moored",
    6: "Aground",
    7: "Engaged in fishing",
    8: "Under way sailing",
    14: "AIS-SART active",
}


def ship_type_name(code: int | None) -> str | None:
    if code is None or code == 0:
        return None
    if code in SHIP_TYPES:
        return SHIP_TYPES[code]
    for lo, name in (
        (20, "Wing in ground"),
        (40, "High-speed craft"),
        (60, "Passenger"),
        (70, "Cargo"),
        (80, "Tanker"),
        (90, "Other"),
    ):
        if lo <= code < lo + 10:
            return name
    return None


def nmea_checksum(body: str) -> str:
    c = 0
    for ch in body:
        c ^= ord(ch)
    return f"{c:02X}"


def armor_to_bits(payload: str, fill: int = 0) -> str:
    bits = []
    for ch in payload:
        v = ord(ch) - 48
        if v > 40:
            v -= 8
        if not 0 <= v < 64:
            raise ValueError(f"bad payload character {ch!r}")
        bits.append(format(v, "06b"))
    s = "".join(bits)
    return s[: len(s) - fill] if fill else s


def bits_to_armor(bits: str) -> tuple[str, int]:
    fill = (-len(bits)) % 6
    bits += "0" * fill
    out = []
    for i in range(0, len(bits), 6):
        v = int(bits[i : i + 6], 2)
        out.append(chr(v + 48 if v < 40 else v + 56))
    return "".join(out), fill


def _u(bits: str, start: int, length: int) -> int | None:
    seg = bits[start : start + length]
    if len(seg) < length:
        return None
    return int(seg, 2)


def _s(bits: str, start: int, length: int) -> int | None:
    v = _u(bits, start, length)
    if v is None:
        return None
    return v - (1 << length) if v & (1 << (length - 1)) else v


def _text(bits: str, start: int, length: int) -> str | None:
    seg = bits[start : start + length]
    chars = [SIXBIT_TEXT[int(seg[i : i + 6], 2)] for i in range(0, len(seg) - len(seg) % 6, 6)]
    t = "".join(chars).split("@", 1)[0].strip()
    return t or None


def _pos(bits: str, lon_at: int, lat_at: int) -> tuple[float | None, float | None]:
    lon, lat = _s(bits, lon_at, 28), _s(bits, lat_at, 27)
    if lon is None or lat is None:
        return None, None
    lon_d, lat_d = lon / 600000.0, lat / 600000.0
    if abs(lon_d) > 180 or abs(lat_d) > 90:  # 181 / 91 mean "not available"
        return None, None
    return lat_d, lon_d


def _sog(v: int | None) -> float | None:
    return None if v is None or v >= 1023 else v / 10.0


def _cog(v: int | None) -> float | None:
    return None if v is None or v >= 3600 else v / 10.0


def _hdg(v: int | None) -> float | None:
    return None if v is None or v >= 360 else float(v)


def decode_payload(bits: str) -> dict[str, Any] | None:
    """Decode the AIS message types that matter for a map: 1-3, 5, 18, 19, 21 and 24."""
    mtype = _u(bits, 0, 6)
    mmsi = _u(bits, 8, 30)
    if mtype is None or mmsi is None:
        return None
    m: dict[str, Any] = {"type": mtype, "mmsi": mmsi}
    if mtype in (1, 2, 3):
        m["lat"], m["lon"] = _pos(bits, 61, 89)
        m["status"] = _u(bits, 38, 4)
        m["speed"], m["course"], m["heading"] = _sog(_u(bits, 50, 10)), _cog(_u(bits, 116, 12)), _hdg(_u(bits, 128, 9))
    elif mtype in (18, 19):
        m["lat"], m["lon"] = _pos(bits, 57, 85)
        m["speed"], m["course"], m["heading"] = _sog(_u(bits, 46, 10)), _cog(_u(bits, 112, 12)), _hdg(_u(bits, 124, 9))
        if mtype == 19:
            m["shipname"] = _text(bits, 143, 120)
            m["shiptype"] = _u(bits, 263, 8)
    elif mtype == 5:
        m["callsign"] = _text(bits, 70, 42)
        m["shipname"] = _text(bits, 112, 120)
        m["shiptype"] = _u(bits, 232, 8)
        bow, stern = _u(bits, 240, 9), _u(bits, 249, 9)
        if bow is not None and stern is not None and bow + stern:
            m["length_m"] = bow + stern
        m["destination"] = _text(bits, 302, 120)
    elif mtype == 21:
        m["shipname"] = _text(bits, 43, 120)
        m["lat"], m["lon"] = _pos(bits, 164, 192)
        m["aid_to_navigation"] = True
    elif mtype == 24:
        part = _u(bits, 38, 2)
        if part == 0:
            m["shipname"] = _text(bits, 40, 120)
        elif part == 1:
            m["shiptype"] = _u(bits, 40, 8)
            m["callsign"] = _text(bits, 90, 42)
    else:
        return None
    return m


class NmeaAssembler:
    """Joins multi-sentence AIVDM messages and decodes them."""

    def __init__(self, max_age_s: float = 10.0, clock=time.monotonic):
        self._parts: dict[tuple[str, str], tuple[float, list[str | None], int]] = {}
        self.max_age_s = max_age_s
        self.clock = clock

    def feed(self, line: str) -> dict[str, Any] | None:
        line = line.strip()
        bang = line.find("!")
        if bang < 0:
            return None
        line = line[bang:]  # drop any tag block
        if "*" not in line:
            return None
        body, _, cs = line[1:].partition("*")
        if nmea_checksum(body) != cs[:2].upper():
            return None
        f = body.split(",")
        if len(f) < 7 or not f[0].endswith(("VDM", "VDO")):
            return None
        try:
            total, num = int(f[1]), int(f[2])
            fill = int(f[6] or 0)
        except ValueError:
            return None
        seq, chan, payload = f[3], f[4], f[5]
        if total == 1:
            return decode_payload(armor_to_bits(payload, fill))
        now = self.clock()
        for k in [k for k, v in self._parts.items() if now - v[0] > self.max_age_s]:
            del self._parts[k]
        key = (seq, chan)
        _, parts, _ = self._parts.get(key, (now, [None] * total, 0))
        if len(parts) != total or not 1 <= num <= total:
            return None
        parts[num - 1] = payload
        self._parts[key] = (now, parts, fill if num == total else 0)
        if all(p is not None for p in parts):
            del self._parts[key]
            return decode_payload(armor_to_bits("".join(parts), fill))  # type: ignore[arg-type]
        return None


def encode_sentences(bits: str, channel: str = "A", seq: int = 0, max_chars: int = 60) -> list[str]:
    """Build AIVDM sentences for a bit string (used by demo mode and tests)."""
    payload, fill = bits_to_armor(bits)
    chunks = [payload[i : i + max_chars] for i in range(0, len(payload), max_chars)] or [""]
    out = []
    for i, ch in enumerate(chunks, 1):
        last = i == len(chunks)
        body = f"AIVDM,{len(chunks)},{i},{seq if len(chunks) > 1 else ''},{channel},{ch},{fill if last else 0}"
        out.append(f"!{body}*{nmea_checksum(body)}")
    return out


def _ubits(v: int, n: int) -> str:
    return format(v & ((1 << n) - 1), f"0{n}b")


def _textbits(s: str, nchars: int) -> str:
    s = (s.upper() + "@" * nchars)[:nchars]
    return "".join(format(SIXBIT_TEXT.index(c) if c in SIXBIT_TEXT else 0, "06b") for c in s)


def encode_position(
    mmsi: int, lat: float, lon: float, speed: float, course: float, heading: int | None = None, status: int = 0
) -> str:
    """Bits of a type 1 position report."""
    hdg = 511 if heading is None else int(heading) % 360
    return (
        _ubits(1, 6)
        + _ubits(0, 2)
        + _ubits(mmsi, 30)
        + _ubits(status, 4)
        + _ubits(128, 8)
        + _ubits(min(1022, round(speed * 10)), 10)
        + "1"
        + _ubits(round(lon * 600000), 28)
        + _ubits(round(lat * 600000), 27)
        + _ubits(round(course * 10) % 3600, 12)
        + _ubits(hdg, 9)
        + _ubits(30, 6)
        + _ubits(0, 2)
        + _ubits(0, 3)
        + "0"
        + _ubits(0, 19)
    )


def encode_static(mmsi: int, name: str, callsign: str, shiptype: int, destination: str, length_m: int = 0) -> str:
    """Bits of a type 5 static and voyage report."""
    bow = length_m // 2
    return (
        _ubits(5, 6)
        + _ubits(0, 2)
        + _ubits(mmsi, 30)
        + _ubits(0, 2)
        + _ubits(0, 30)
        + _textbits(callsign, 7)
        + _textbits(name, 20)
        + _ubits(shiptype, 8)
        + _ubits(bow, 9)
        + _ubits(length_m - bow, 9)
        + _ubits(0, 6)
        + _ubits(0, 6)
        + _ubits(1, 4)
        + _ubits(0, 4)
        + _ubits(0, 5)
        + _ubits(24, 5)
        + _ubits(60, 6)
        + _ubits(0, 8)
        + _textbits(destination, 20)
        + "0"
        + "0"
    )


def normalize_json(obj: dict[str, Any], assembler: NmeaAssembler | None = None) -> dict[str, Any] | None:
    """Accept AIS-catcher's JSON output (decoded fields, or just the ``nmea`` list)."""
    if "mmsi" not in obj and "nmea" in obj and assembler is not None:
        msg = None
        for s in obj["nmea"]:
            msg = assembler.feed(s) or msg
        return msg
    if "mmsi" not in obj:
        return None
    m = {"mmsi": int(obj["mmsi"]), "type": obj.get("type")}
    for k in ("lat", "lon", "speed", "course", "heading", "shipname", "callsign", "shiptype", "destination", "status"):
        if obj.get(k) is not None:
            m[k] = obj[k]
    if m.get("lat") is not None and (abs(m["lat"]) > 90 or abs(m.get("lon", 0)) > 180):
        m.pop("lat"), m.pop("lon", None)
    if m.get("speed") is not None and m["speed"] >= 102.3:
        m.pop("speed")
    if m.get("course") is not None and m["course"] >= 360:
        m.pop("course")
    if m.get("heading") is not None and m["heading"] >= 360:
        m.pop("heading")
    return m


def ingest_message(store: Store, m: dict[str, Any]) -> None:
    mmsi = str(m["mmsi"])
    shiptype = m.get("shiptype")
    info = {
        "mmsi": mmsi,
        "callsign": m.get("callsign"),
        "ship_type": ship_type_name(shiptype) if isinstance(shiptype, int) else shiptype,
        "destination": m.get("destination"),
        "status": NAV_STATUS.get(m["status"]) if isinstance(m.get("status"), int) else None,
        "length_m": m.get("length_m"),
        "heading": m.get("heading"),
        "aid_to_navigation": m.get("aid_to_navigation"),
    }
    course = m.get("course")
    if course is None:
        course = m.get("heading")
    store.update(
        "ship",
        mmsi,
        m.get("lat"),
        m.get("lon") if m.get("lat") is not None else None,
        label=m.get("shipname"),
        speed_kn=m.get("speed"),
        course=course,
        info=info,
    )


class LineHandler:
    """Routes one received line (JSON or NMEA) into the store."""

    def __init__(self, store: Store):
        self.store = store
        self.asm = NmeaAssembler()
        self.count = 0

    def handle(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        msg = None
        if line.startswith("{"):
            try:
                msg = normalize_json(json.loads(line), self.asm)
            except (ValueError, TypeError, KeyError):
                return
        else:
            try:
                msg = self.asm.feed(line)
            except ValueError:
                return
        if msg:
            self.count += 1
            ingest_message(self.store, msg)


class _Udp(asyncio.DatagramProtocol):
    def __init__(self, handler: LineHandler):
        self.handler = handler

    def datagram_received(self, data: bytes, addr) -> None:
        for line in data.decode("ascii", "replace").splitlines():
            self.handler.handle(line)


async def run_udp(store: Store, host: str, port: int) -> None:
    handler = LineHandler(store)
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(lambda: _Udp(handler), local_addr=(host, port))
    try:
        while True:
            store.set_source_status("ais", True, f"listening on udp {host}:{port}, {handler.count} messages")
            await asyncio.sleep(5)
    finally:
        transport.close()


async def run_tcp(store: Store, host: str, port: int) -> None:
    handler = LineHandler(store)
    delay = 2.0
    while True:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            store.set_source_status("ais", True, f"connected to tcp {host}:{port}")
            delay = 2.0
            while line := await reader.readline():
                handler.handle(line.decode("ascii", "replace"))
            writer.close()
            store.set_source_status("ais", False, f"tcp {host}:{port} closed")
        except OSError as e:
            store.set_source_status("ais", False, f"tcp {host}:{port}: {e}")
        await asyncio.sleep(delay)
        delay = min(60.0, delay * 2)
