"""Satellite positions and passes from public two-line element sets (CelesTrak by default).

Positions use the SGP4 model (``sgp4`` package). Element sets are cached on disk and refreshed
at most every 12 hours, as CelesTrak asks of automated clients.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from sgp4.api import SGP4_ERRORS, WGS72, Satrec, jday

from .. import geo
from ..store import Store

log = logging.getLogger("skyfold.sats")

CELESTRAK_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP={group}&FORMAT=tle"
REFRESH_S = 12 * 3600


@dataclass
class Sat:
    name: str
    norad: str
    rec: Satrec

    def ecef(self, ts: float) -> tuple[float, float, float] | None:
        t = time.gmtime(ts)
        jd, fr = jday(t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec + (ts % 1))
        err, r, _ = self.rec.sgp4(jd, fr)
        if err != 0 or not all(math.isfinite(c) for c in r):
            if err:
                log.debug("%s: %s", self.name, SGP4_ERRORS.get(err, err))
            return None
        return geo.teme_to_ecef(r, ts)

    def subpoint(self, ts: float) -> tuple[float, float, float] | None:
        e = self.ecef(ts)
        return None if e is None else geo.ecef_to_geodetic(*e)


def parse_tle(text: str) -> list[Sat]:
    """Parse 2-line or 3-line (name + 2 lines) element sets."""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    sats: list[Sat] = []
    i = 0
    while i < len(lines):
        name = None
        if not lines[i].startswith(("1 ", "2 ")) and i + 1 < len(lines) and lines[i + 1].startswith("1 "):
            name = lines[i].lstrip("0 ").strip()
            i += 1
        if i + 1 < len(lines) and lines[i].startswith("1 ") and lines[i + 1].startswith("2 "):
            l1, l2 = lines[i], lines[i + 1]
            try:
                rec = Satrec.twoline2rv(l1, l2)
            except ValueError:
                i += 2
                continue
            norad = l1[2:7].strip()
            sats.append(Sat(name or f"NORAD {norad}", norad, rec))
            i += 2
        else:
            i += 1
    return sats


def synthetic_sat(
    name: str,
    norad: int,
    epoch_ts: float,
    inclination_deg: float,
    raan_deg: float,
    mean_anomaly_deg: float,
    revs_per_day: float,
    ecc: float = 0.001,
) -> Sat:
    """A made-up satellite (demo mode): orbital elements built directly, no external data."""
    rec = Satrec()
    epoch = (epoch_ts / 86400.0 + 2440587.5) - 2433281.5  # days since 1949-12-31 00:00 UT
    rec.sgp4init(
        WGS72,
        "i",
        norad,
        epoch,
        0.0,
        0.0,
        0.0,
        ecc,
        math.radians(40.0),
        math.radians(inclination_deg),
        math.radians(mean_anomaly_deg),
        revs_per_day * 2 * math.pi / 1440.0,
        math.radians(raan_deg),
    )
    return Sat(name, str(norad), rec)


def find_passes(
    sat: Sat,
    lat: float,
    lon: float,
    h_km: float,
    start: float,
    hours: float = 12.0,
    step_s: float = 30.0,
    min_el: float = 0.0,
) -> list[dict[str, Any]]:
    """Passes above ``min_el`` in the window, with rise/set refined to about one second."""

    def el_at(t: float) -> float | None:
        e = sat.ecef(t)
        return None if e is None else geo.look_angles(lat, lon, h_km, e)[1]

    def refine(t0: float, t1: float, rising: bool) -> float:
        for _ in range(12):
            mid = (t0 + t1) / 2
            e = el_at(mid)
            above = e is not None and e > min_el
            if above == rising:
                t1 = mid
            else:
                t0 = mid
        return (t0 + t1) / 2

    passes = []
    end = start + hours * 3600
    t = start
    prev = el_at(t)
    if prev is None:
        return []
    aos = start if prev > min_el else None
    best_el, best_t = (prev, t) if aos else (-90.0, t)
    while t < end:
        t2 = t + step_s
        e = el_at(t2)
        if e is None:
            break
        if aos is None and e > min_el >= prev:
            aos = refine(t, t2, True)
            best_el, best_t = e, t2
        elif aos is not None:
            if e > best_el:
                best_el, best_t = e, t2
            if e <= min_el < prev:
                los = refine(t, t2, False)
                passes.append(_pass_record(sat, lat, lon, h_km, aos, los, best_t, best_el))
                aos = None
        prev, t = e, t2
    return passes


def _pass_record(
    sat: Sat, lat: float, lon: float, h_km: float, aos: float, los: float, tca: float, max_el: float
) -> dict[str, Any]:
    def az(t: float) -> float | None:
        e = sat.ecef(t)
        return None if e is None else round(geo.look_angles(lat, lon, h_km, e)[0])

    return {
        "sat": sat.name,
        "norad": sat.norad,
        "aos": round(aos),
        "los": round(los),
        "tca": round(tca),
        "max_el": round(max_el, 1),
        "aos_az": az(aos),
        "los_az": az(los),
    }


def ground_track(
    sat: Sat, ts: float, minutes_back: int = 45, minutes_ahead: int = 90, step_s: int = 60
) -> list[list[float]]:
    pts = []
    for k in range(-minutes_back * 60, minutes_ahead * 60 + 1, step_s):
        sp = sat.subpoint(ts + k)
        if sp:
            pts.append([round(sp[0], 3), round(sp[1], 3)])
    return pts


class SatelliteTracker:
    """Keeps the satellite list, publishes current positions and a rolling pass list."""

    def __init__(
        self,
        store: Store,
        observer: tuple[float, float, float],
        groups: list[str] | None = None,
        tle_file: str | None = None,
        cache_dir: str | None = None,
        max_sats: int = 150,
        min_el: float = 10.0,
    ):
        self.store = store
        self.observer = observer
        self.groups = groups or []
        self.tle_file = tle_file
        self.cache_dir = cache_dir
        self.max_sats = max_sats
        self.min_el = min_el
        self.sats: dict[str, Sat] = {}
        self.passes: list[dict[str, Any]] = []
        self.loaded_at = 0.0

    def set_sats(self, sats: list[Sat]) -> None:
        self.sats = {s.norad: s for s in sats[: self.max_sats]}

    # ---- element sets --------------------------------------------------------------------------
    def _cache_path(self, group: str) -> str | None:
        if not self.cache_dir:
            return None
        return os.path.join(self.cache_dir, f"tle-{urllib.parse.quote(group, safe='')}.txt")

    def _load_group(self, group: str) -> str:
        path = self._cache_path(group)
        if path and os.path.exists(path) and time.time() - os.path.getmtime(path) < REFRESH_S:
            with open(path, encoding="ascii", errors="replace") as f:
                return f.read()
        url = CELESTRAK_URL.format(group=urllib.parse.quote(group))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "skyfold"})
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - fixed public URL
                text = r.read().decode("ascii", "replace")
            if "1 " not in text:
                raise ValueError("no element sets in the answer")
        except Exception:
            if path and os.path.exists(path):  # stale cache beats nothing
                with open(path, encoding="ascii", errors="replace") as f:
                    return f.read()
            raise
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="ascii") as f:
                f.write(text)
            os.replace(tmp, path)
        return text

    def load(self) -> int:
        sats: list[Sat] = []
        if self.tle_file:
            with open(self.tle_file, encoding="ascii", errors="replace") as f:
                sats += parse_tle(f.read())
        for g in self.groups:
            sats += parse_tle(self._load_group(g))
        seen: set[str] = set()
        unique = [s for s in sats if not (s.norad in seen or seen.add(s.norad))]
        self.set_sats(unique)
        self.loaded_at = time.time()
        return len(self.sats)

    # ---- periodic work ---------------------------------------------------------------------------
    def publish_positions(self, ts: float | None = None) -> int:
        ts = time.time() if ts is None else ts
        lat0, lon0, h0 = self.observer
        n = 0
        for s in self.sats.values():
            e = s.ecef(ts)
            if e is None:
                continue
            lat, lon, alt = geo.ecef_to_geodetic(*e)
            e2 = s.ecef(ts + 10)
            course = speed = None
            if e2 is not None:
                lat2, lon2, _ = geo.ecef_to_geodetic(*e2)
                course = geo.bearing_deg(lat, lon, lat2, lon2)
                speed = math.dist(e, e2) / 10.0 * 3600 / 1.852  # km/s -> knots
            az, el, rng = geo.look_angles(lat0, lon0, h0, e)
            self.store.update(
                "satellite",
                s.norad,
                lat,
                lon,
                label=s.name,
                alt_m=alt * 1000,
                course=course,
                speed_kn=speed,
                ts=ts,
                info={
                    "norad": s.norad,
                    "azimuth": round(az, 1),
                    "elevation": round(el, 1),
                    "range_km": round(rng),
                    "footprint_km": round(geo.footprint_radius_km(alt)),
                    "visible": el > 0,
                },
            )
            n += 1
        return n

    def compute_passes(self, ts: float | None = None, hours: float = 12.0) -> list[dict[str, Any]]:
        ts = time.time() if ts is None else ts
        lat0, lon0, h0 = self.observer
        out: list[dict[str, Any]] = []
        for s in list(self.sats.values()):
            out += find_passes(s, lat0, lon0, h0, ts, hours=hours, min_el=0.0)
        out = [p for p in out if p["max_el"] >= self.min_el]
        out.sort(key=lambda p: p["aos"])
        self.passes = out
        return out

    def track(self, norad: str, ts: float | None = None) -> list[list[float]] | None:
        s = self.sats.get(norad)
        return None if s is None else ground_track(s, time.time() if ts is None else ts)

    async def run(self, load: bool = True) -> None:
        while True:
            try:
                if load and time.time() - self.loaded_at > REFRESH_S:
                    n = await asyncio.to_thread(self.load)
                    self.store.set_source_status("satellites", True, f"{n} satellites loaded")
                    await asyncio.to_thread(self.compute_passes)
                break
            except Exception as e:  # noqa: BLE001
                self.store.set_source_status("satellites", False, f"element sets unavailable: {e}")
                await asyncio.sleep(300)
        if not load:
            await asyncio.to_thread(self.compute_passes)
            self.store.set_source_status("satellites", True, f"{len(self.sats)} satellites")
        last_passes = time.time()
        while True:
            self.publish_positions()
            if time.time() - last_passes > 600:
                last_passes = time.time()
                if load and time.time() - self.loaded_at > REFRESH_S:
                    try:
                        await asyncio.to_thread(self.load)
                    except Exception as e:  # noqa: BLE001
                        self.store.set_source_status("satellites", False, f"refresh failed: {e}")
                await asyncio.to_thread(self.compute_passes)
            await asyncio.sleep(2.0)
