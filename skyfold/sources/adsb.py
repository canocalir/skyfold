"""Aircraft from readsb / dump1090 / tar1090 ``aircraft.json`` (a URL or a local file)."""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from typing import Any

from ..store import Store

log = logging.getLogger("skyfold.adsb")

FT_TO_M = 0.3048


def parse_aircraft_json(doc: dict[str, Any], max_age_s: float = 60.0) -> list[dict[str, Any]]:
    """Turn a readsb/dump1090 ``aircraft.json`` document into flat records with a position.

    The format is shared by readsb, dump1090-fa, dump1090-mutability and tar1090. Older
    dump1090 builds use ``altitude`` / ``speed`` instead of ``alt_baro`` / ``gs``.
    """
    now = doc.get("now")
    out = []
    for a in doc.get("aircraft", []):
        lat, lon = a.get("lat"), a.get("lon")
        if lat is None or lon is None:
            continue
        seen = a.get("seen_pos", a.get("seen", 0)) or 0
        if seen > max_age_s:
            continue
        hexid = str(a.get("hex", "")).strip().lower().lstrip("~")
        if not hexid:
            continue
        alt = a.get("alt_baro", a.get("altitude"))
        on_ground = alt == "ground"
        alt_m = None if on_ground or alt is None else float(alt) * FT_TO_M
        if a.get("alt_geom") is not None and alt_m is None and not on_ground:
            alt_m = float(a["alt_geom"]) * FT_TO_M
        callsign = (a.get("flight") or "").strip()
        out.append(
            {
                "id": hexid,
                "lat": float(lat),
                "lon": float(lon),
                "label": callsign or hexid.upper(),
                "alt_m": 0.0 if on_ground else alt_m,
                "speed_kn": a.get("gs", a.get("speed")),
                "course": a.get("track", a.get("true_heading")),
                "ts": None if now is None else float(now) - float(seen),
                "info": {
                    "callsign": callsign or None,
                    "hex": hexid.upper(),
                    "squawk": a.get("squawk"),
                    "registration": a.get("r"),
                    "type": a.get("t"),
                    "category": a.get("category"),
                    "vertical_rate_fpm": a.get("baro_rate", a.get("geom_rate", a.get("vert_rate"))),
                    "on_ground": on_ground or None,
                    "rssi": a.get("rssi"),
                    "emergency": a.get("emergency") if a.get("emergency") not in (None, "none") else None,
                },
            }
        )
    return out


def ingest(store: Store, doc: dict[str, Any]) -> int:
    rows = parse_aircraft_json(doc)
    for r in rows:
        store.update(
            "aircraft",
            r["id"],
            r["lat"],
            r["lon"],
            label=r["label"],
            alt_m=r["alt_m"],
            speed_kn=r["speed_kn"],
            course=r["course"],
            info=r["info"],
        )
    return len(rows)


def _read(src: str, timeout: float = 5.0) -> dict[str, Any]:
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "skyfold"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - user-configured URL
            return json.load(r)
    with open(src, encoding="utf-8") as f:
        return json.load(f)


async def run(store: Store, src: str, interval_s: float = 1.0) -> None:
    """Poll ``src`` forever. Errors are reported in the source status, never raised."""
    name = "adsb"
    while True:
        try:
            doc = await asyncio.to_thread(_read, src)
            n = ingest(store, doc)
            store.set_source_status(name, True, f"{n} aircraft with position")
        except Exception as e:  # noqa: BLE001 - keep polling whatever happens
            log.debug("adsb read failed: %s", e)
            store.set_source_status(name, False, f"cannot read {src}: {e}")
        await asyncio.sleep(interval_s)
