"""APRS stations from Direwolf: a KISS TCP connection (Direwolf's default port 8001) or a text log.

Packets are parsed from AX.25 (KISS) or TNC2 text (``SRC>DEST,PATH:info``). Supported position
formats: uncompressed, compressed, Mic-E and objects / items.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any

from ..store import Store

log = logging.getLogger("skyfold.aprs")

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD

SYMBOLS = {
    ">": "Car",
    "k": "Truck",
    "u": "Truck",
    "v": "Van",
    "<": "Motorcycle",
    "b": "Bicycle",
    "[": "Walker",
    "-": "House",
    "_": "Weather station",
    "#": "Digipeater",
    "&": "Gateway",
    "r": "Repeater",
    "O": "Balloon",
    "'": "Small aircraft",
    "^": "Aircraft",
    "X": "Helicopter",
    "s": "Boat",
    "Y": "Yacht",
    "y": "Antenna",
    "a": "Ambulance",
    "f": "Fire truck",
    "j": "Jeep",
    "R": "RV",
    "/": "Dot",
    "n": "Node",
}


# ---- KISS / AX.25 ----------------------------------------------------------------------------------
class KissDecoder:
    """Splits a KISS byte stream into frames."""

    def __init__(self):
        self._buf = bytearray()
        self._in_frame = False
        self._esc = False

    def feed(self, data: bytes) -> list[bytes]:
        frames = []
        for b in data:
            if b == FEND:
                if self._in_frame and self._buf:
                    frames.append(bytes(self._buf))
                self._buf.clear()
                self._in_frame = True
                self._esc = False
            elif not self._in_frame:
                continue
            elif self._esc:
                self._buf.append(FEND if b == TFEND else FESC if b == TFESC else b)
                self._esc = False
            elif b == FESC:
                self._esc = True
            else:
                self._buf.append(b)
        return frames


def kiss_encode(payload: bytes, port: int = 0) -> bytes:
    body = bytearray([(port & 0x0F) << 4])
    for b in payload:
        if b == FEND:
            body += bytes([FESC, TFEND])
        elif b == FESC:
            body += bytes([FESC, TFESC])
        else:
            body.append(b)
    return bytes([FEND]) + bytes(body) + bytes([FEND])


def _addr(raw: bytes) -> str:
    call = "".join(chr(c >> 1) for c in raw[:6]).strip()
    ssid = (raw[6] >> 1) & 0x0F
    return f"{call}-{ssid}" if ssid else call


def ax25_to_tnc2(frame: bytes) -> str | None:
    """Convert an AX.25 UI frame (KISS command byte included) to TNC2 text."""
    if not frame or frame[0] & 0x0F != 0:  # only data frames
        return None
    f = frame[1:]
    addrs = []
    i = 0
    while i + 7 <= len(f):
        a = f[i : i + 7]
        name = _addr(a)
        if len(addrs) >= 2 and a[6] & 0x80:
            name += "*"
        addrs.append(name)
        i += 7
        if a[6] & 0x01:
            break
    if len(addrs) < 2 or i + 2 > len(f) or f[i] != 0x03 or f[i + 1] != 0xF0:
        return None
    info = f[i + 2 :].decode("latin-1").rstrip("\r\n")
    path = ",".join([addrs[0]] + addrs[2:])
    return f"{addrs[1]}>{path}:{info}"


def tnc2_to_ax25(line: str) -> bytes:
    """Build an AX.25 UI frame from TNC2 text (used by demo mode and tests)."""
    head, info = line.split(":", 1)
    src, path = head.split(">", 1)
    parts = path.split(",")
    calls = [parts[0], src] + parts[1:]
    out = bytearray()
    for n, c in enumerate(calls):
        call, _, ssid = c.rstrip("*").partition("-")
        out += bytes((ord(ch) << 1) for ch in call.upper().ljust(6)[:6])
        sb = 0x60 | ((int(ssid or 0) & 0x0F) << 1)
        if n == len(calls) - 1:
            sb |= 0x01
        out.append(sb)
    out += b"\x03\xf0" + info.encode("latin-1")
    return bytes(out)


# ---- APRS info field --------------------------------------------------------------------------------
_UNCOMP = re.compile(r"^(\d{2})([0-9 .]{2}\.[0-9 ]{2})([NS])(.)(\d{3})([0-9 .]{2}\.[0-9 ]{2})([EW])(.)(.*)$", re.S)
_CSE_SPD = re.compile(r"^(\d{3})/(\d{3})")
_ALT = re.compile(r"/A=(-?\d{6})")


def _b91(s: str) -> int:
    v = 0
    for ch in s:
        v = v * 91 + (ord(ch) - 33)
    return v


def _num(s: str) -> float:
    return float(s.replace(" ", "0"))


def parse_position(body: str) -> dict[str, Any] | None:
    """Parse an uncompressed or compressed position (the part after the data type and timestamp)."""
    m = _UNCOMP.match(body)
    if m:
        lat = int(m.group(1)) + _num(m.group(2)) / 60.0
        lon = int(m.group(5)) + _num(m.group(6)) / 60.0
        if m.group(3) == "S":
            lat = -lat
        if m.group(7) == "W":
            lon = -lon
        out: dict[str, Any] = {"lat": lat, "lon": lon, "symbol": m.group(4) + m.group(8)}
        comment = m.group(9)
        cs = _CSE_SPD.match(comment)
        if cs:
            out["course"], out["speed_kn"] = float(cs.group(1)) % 360, float(cs.group(2))
            comment = comment[7:]
        out["comment"] = comment
        return out
    if len(body) >= 13 and (body[0] in "/\\" or body[0].isalpha()):
        try:
            lat = 90.0 - _b91(body[1:5]) / 380926.0
            lon = -180.0 + _b91(body[5:9]) / 190463.0
        except (ValueError, IndexError):
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        out = {"lat": lat, "lon": lon, "symbol": body[0] + body[9], "comment": body[13:]}
        c, s, t = body[10], body[11], body[12]
        if c != " " and "!" <= c <= "z" and (ord(t) - 33) & 0x18 != 0x10 and c not in "{|":
            cv = ord(c) - 33
            if cv <= 89:
                out["course"] = float(cv * 4 % 360)
                out["speed_kn"] = round(1.08 ** (ord(s) - 33) - 1, 1)
        return out
    return None


def parse_mic_e(dest: str, info: str) -> dict[str, Any] | None:
    dest = dest.split("-")[0]
    if len(dest) < 6 or len(info) < 9:
        return None
    digits = []
    for ch in dest[:6]:
        if ch.isdigit():
            digits.append(int(ch))
        elif "A" <= ch <= "J":
            digits.append(ord(ch) - 65)
        elif "P" <= ch <= "Y":
            digits.append(ord(ch) - 80)
        elif ch in "KLZ":
            digits.append(0)
        else:
            return None
    lat = digits[0] * 10 + digits[1] + (digits[2] * 10 + digits[3] + (digits[4] * 10 + digits[5]) / 100.0) / 60.0
    if not ("P" <= dest[3] <= "Z"):  # 0-9 or L mean south
        lat = -lat
    lon_off = 100 if "P" <= dest[4] <= "Z" else 0
    west = "P" <= dest[5] <= "Z"
    d = ord(info[1]) - 28 + lon_off
    if 180 <= d <= 189:
        d -= 80
    elif 190 <= d <= 199:
        d -= 190
    mi = ord(info[2]) - 28
    if mi >= 60:
        mi -= 60
    hu = ord(info[3]) - 28
    lon = d + (mi + hu / 100.0) / 60.0
    if west:
        lon = -lon
    sp = ord(info[4]) - 28
    dc = ord(info[5]) - 28
    se = ord(info[6]) - 28
    speed = sp * 10 + dc // 10
    if speed >= 800:
        speed -= 800
    course = (dc % 10) * 100 + se
    if course >= 400:
        course -= 400
    out: dict[str, Any] = {
        "lat": lat,
        "lon": lon,
        "symbol": info[8] + info[7],
        "speed_kn": float(speed),
        "comment": info[9:],
    }
    if 0 < course <= 360:
        out["course"] = float(course % 360)
    return out


def parse_packet(line: str) -> dict[str, Any] | None:
    """Parse one TNC2 packet into a station record with a position, or None."""
    line = line.strip()
    if ">" not in line or ":" not in line:
        return None
    head, info = line.split(":", 1)
    src, _, path = head.partition(">")
    src = src.strip()
    if not src or not info:
        return None
    if info.startswith("}"):  # third-party: parse the inner packet
        return parse_packet(info[1:])
    dest = path.split(",")[0]
    dti = info[0]
    rec: dict[str, Any] | None = None
    name = src
    if dti in "!=":
        rec = parse_position(info[1:])
    elif dti in "/@":
        rec = parse_position(info[8:])
    elif dti in "`'\x1c\x1d":
        rec = parse_mic_e(dest, info)
    elif dti == ";" and len(info) >= 18:
        name = info[1:10].strip()
        if info[10] == "_":  # killed object
            return None
        rec = parse_position(info[18:])
    elif dti == ")":
        m = re.match(r"^\)([^!_]{3,9})([!_])", info)
        if m and m.group(2) == "!":
            name = m.group(1).strip()
            rec = parse_position(info[m.end() :])
    if not rec:
        return None
    comment = rec.pop("comment", "") or ""
    alt = _ALT.search(comment)
    if alt:
        rec["alt_m"] = int(alt.group(1)) * 0.3048
        comment = _ALT.sub("", comment)
    rec["comment"] = comment.strip()[:120] or None
    rec["id"] = name
    rec["source"] = src
    rec["path"] = path
    sym = rec.get("symbol", "//")
    rec["symbol_name"] = SYMBOLS.get(sym[1:2])
    return rec


def ingest_line(store: Store, line: str) -> bool:
    rec = parse_packet(line)
    if not rec:
        return False
    store.update(
        "aprs",
        rec["id"],
        rec["lat"],
        rec["lon"],
        label=rec["id"],
        alt_m=rec.get("alt_m"),
        speed_kn=rec.get("speed_kn"),
        course=rec.get("course"),
        info={
            "symbol": rec.get("symbol"),
            "type": rec.get("symbol_name"),
            "comment": rec.get("comment"),
            "path": rec.get("path"),
            "via": rec["source"] if rec["source"] != rec["id"] else None,
        },
    )
    return True


async def run_kiss(store: Store, host: str, port: int) -> None:
    delay = 2.0
    while True:
        try:
            reader, writer = await asyncio.open_connection(host, port)
            store.set_source_status("aprs", True, f"KISS connected to {host}:{port}")
            delay = 2.0
            dec = KissDecoder()
            while data := await reader.read(4096):
                for frame in dec.feed(data):
                    text = ax25_to_tnc2(frame)
                    if text:
                        ingest_line(store, text)
            writer.close()
            store.set_source_status("aprs", False, f"KISS {host}:{port} closed")
        except OSError as e:
            store.set_source_status("aprs", False, f"KISS {host}:{port}: {e}")
        await asyncio.sleep(delay)
        delay = min(60.0, delay * 2)


# Direwolf text output looks like "[0.4] N0CALL-9>APDW16,WIDE1-1:!...". Strip any "[...]" prefix.
_LOG_PREFIX = re.compile(r"^\s*\[[^\]]*\]\s*")


def log_line_to_tnc2(line: str) -> str | None:
    line = _LOG_PREFIX.sub("", line.strip())
    if "," in line and line.count(",") >= 5 and ">" not in line.split(",")[0]:
        # Direwolf "-l" CSV log: chan,utime,isotime,source,heard,level,error,dti,name,symbol,lat,lon,...
        return None
    return line if ">" in line and ":" in line else None


def ingest_csv_log_row(store: Store, row: list[str]) -> bool:
    """Direwolf ``-l`` CSV rows already contain decoded positions. Columns: chan, utime, isotime,
    source, heard, level, error, dti, name, symbol, latitude, longitude, speed (knots), course,
    altitude (metres), ..., comment (last)."""
    try:
        name = (row[8] or row[3]).strip()
        lat, lon = float(row[10]), float(row[11])
    except (IndexError, ValueError):
        return False
    if not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return False
    speed = _float_or_none(row[12]) if len(row) > 12 else None
    course = _float_or_none(row[13]) if len(row) > 13 else None
    alt = _float_or_none(row[14]) if len(row) > 14 else None
    comment = row[-1].strip()[:120] if len(row) > 15 else None
    store.update(
        "aprs",
        name,
        lat,
        lon,
        label=name,
        speed_kn=speed,
        course=course,
        alt_m=alt,
        info={
            "symbol": row[9] if len(row) > 9 else None,
            "comment": comment or None,
            "via": row[3] if row[3] != name else None,
        },
    )
    return True


def _float_or_none(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


async def run_log(store: Store, path: str) -> None:
    """Follow a text log (TNC2 lines or Direwolf's CSV log). A directory follows its newest file."""
    import csv

    current, fh = None, None
    while True:
        try:
            target = path
            if os.path.isdir(path):
                files = sorted(
                    (f for f in os.listdir(path) if not f.startswith(".")),
                    key=lambda f: os.path.getmtime(os.path.join(path, f)),
                )
                target = os.path.join(path, files[-1]) if files else None
            if target and target != current:
                if fh:
                    fh.close()
                fh = open(target, encoding="latin-1")  # noqa: SIM115 - kept open while following
                fh.seek(0, os.SEEK_END)
                current = target
                store.set_source_status("aprs", True, f"following {target}")
            if fh:
                while line := fh.readline():
                    if line.count(",") >= 10 and line.split(",")[0].strip().isdigit():
                        ingest_csv_log_row(store, next(csv.reader([line])))
                    else:
                        t = log_line_to_tnc2(line)
                        if t:
                            ingest_line(store, t)
            else:
                store.set_source_status("aprs", False, f"no log file in {path}")
        except OSError as e:
            store.set_source_status("aprs", False, f"log {path}: {e}")
        await asyncio.sleep(1.0)
