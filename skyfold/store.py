"""In-memory store of everything currently in the sky, with short trails, replay frames and activity counts."""

from __future__ import annotations

import bisect
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

KINDS = ("aircraft", "ship", "aprs", "satellite")

# How long an object stays on the map after its last report (seconds).
DEFAULT_TTL = {"aircraft": 60.0, "ship": 900.0, "aprs": 1800.0, "satellite": 30.0}

TRAIL_POINTS = 120
TRAIL_MIN_STEP_S = 4.0


@dataclass
class Track:
    kind: str
    id: str
    lat: float
    lon: float
    label: str = ""
    alt_m: float | None = None
    speed_kn: float | None = None
    course: float | None = None
    info: dict[str, Any] = field(default_factory=dict)
    first_seen: float = 0.0
    last_seen: float = 0.0
    messages: int = 0
    trail: deque = field(default_factory=lambda: deque(maxlen=TRAIL_POINTS))

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"

    def to_dict(self, with_trail: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "key": self.key,
            "kind": self.kind,
            "id": self.id,
            "label": self.label or self.id,
            "lat": round(self.lat, 5),
            "lon": round(self.lon, 5),
            "alt_m": None if self.alt_m is None else round(self.alt_m),
            "speed_kn": None if self.speed_kn is None else round(self.speed_kn, 1),
            "course": None if self.course is None else round(self.course, 1),
            "info": dict(self.info),
            "first_seen": round(self.first_seen, 1),
            "last_seen": round(self.last_seen, 1),
            "messages": self.messages,
        }
        if with_trail:
            d["trail"] = [[round(la, 5), round(lo, 5)] for _, la, lo in self.trail]
        return d


class Store:
    """Thread-safe store. Sources call :meth:`update`; the web server reads snapshots."""

    def __init__(
        self,
        ttl: dict[str, float] | None = None,
        frame_every_s: float = 10.0,
        history_s: float = 3600.0,
        clock=time.time,
    ):
        self.ttl = dict(DEFAULT_TTL, **(ttl or {}))
        self.frame_every_s = frame_every_s
        self.history_s = history_s
        self.clock = clock
        self._lock = threading.Lock()
        self._tracks: dict[str, Track] = {}
        self._frames: deque[tuple[float, list[list[Any]]]] = deque()
        self._activity: deque[tuple[float, dict[str, int]]] = deque()
        self._last_frame = 0.0
        self.source_status: dict[str, dict[str, Any]] = {}

    # ---- writes -------------------------------------------------------------------------------
    def update(
        self,
        kind: str,
        obj_id: str,
        lat: float | None = None,
        lon: float | None = None,
        *,
        label: str | None = None,
        alt_m: float | None = None,
        speed_kn: float | None = None,
        course: float | None = None,
        info: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> Track | None:
        """Insert or update one object. Reports without a position only enrich an existing track
        (for example AIS static data) or wait for a later position report."""
        if kind not in KINDS:
            raise ValueError(f"unknown kind {kind!r}")
        if lat is not None and not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return None
        now = self.clock() if ts is None else ts
        key = f"{kind}:{obj_id}"
        with self._lock:
            t = self._tracks.get(key)
            if t is None:
                if lat is None:
                    t = Track(kind, obj_id, float("nan"), float("nan"), first_seen=now)
                else:
                    t = Track(kind, obj_id, lat, lon, first_seen=now)
                self._tracks[key] = t
            if lat is not None:
                t.lat, t.lon = lat, lon
                if not t.trail or now - t.trail[-1][0] >= TRAIL_MIN_STEP_S:
                    t.trail.append((now, lat, lon))
            if label:
                t.label = label
            if alt_m is not None:
                t.alt_m = alt_m
            if speed_kn is not None:
                t.speed_kn = speed_kn
            if course is not None:
                t.course = course
            if info:
                t.info.update({k: v for k, v in info.items() if v not in (None, "")})
            t.last_seen = now
            t.messages += 1
            return t

    def set_source_status(self, name: str, ok: bool, detail: str = "") -> None:
        with self._lock:
            prev = self.source_status.get(name, {})
            self.source_status[name] = {
                "ok": ok,
                "detail": detail,
                "since": prev.get("since") if prev.get("ok") == ok else round(self.clock(), 1),
            }

    def tick(self) -> None:
        """Expire old tracks and record a replay frame and an activity sample when due."""
        now = self.clock()
        with self._lock:
            for key in [k for k, t in self._tracks.items() if now - t.last_seen > self.ttl[t.kind]]:
                del self._tracks[key]
            if now - self._last_frame >= self.frame_every_s:
                self._last_frame = now
                frame = [
                    [t.kind, t.id, round(t.lat, 5), round(t.lon, 5), t.course]
                    for t in self._tracks.values()
                    if t.lat == t.lat  # skip NaN (no position yet)
                ]
                self._frames.append((now, frame))
                counts = {k: 0 for k in KINDS}
                for t in self._tracks.values():
                    if t.lat == t.lat:
                        counts[t.kind] += 1
                self._activity.append((now, counts))
            cutoff = now - self.history_s
            while self._frames and self._frames[0][0] < cutoff:
                self._frames.popleft()
            while self._activity and self._activity[0][0] < cutoff:
                self._activity.popleft()

    # ---- reads --------------------------------------------------------------------------------
    def objects(self) -> list[dict[str, Any]]:
        with self._lock:
            return [t.to_dict() for t in self._tracks.values() if t.lat == t.lat]

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            t = self._tracks.get(key)
            return t.to_dict(with_trail=True) if t is not None and t.lat == t.lat else None

    def counts(self) -> dict[str, int]:
        c = {k: 0 for k in KINDS}
        with self._lock:
            for t in self._tracks.values():
                if t.lat == t.lat:
                    c[t.kind] += 1
        return c

    def frame_at(self, ts: float) -> dict[str, Any] | None:
        """The replay frame closest to (and not after) ``ts``."""
        with self._lock:
            if not self._frames:
                return None
            times = [f[0] for f in self._frames]
            i = bisect.bisect_right(times, ts) - 1
            i = max(0, i)
            t, rows = self._frames[i]
            return {
                "t": round(t, 1),
                "objects": [
                    {"key": f"{k}:{i_}", "kind": k, "id": i_, "lat": la, "lon": lo, "course": c}
                    for k, i_, la, lo, c in rows
                ],
            }

    def activity(self) -> list[list[float]]:
        with self._lock:
            return [[round(t, 1)] + [c[k] for k in KINDS] for t, c in self._activity]

    def history_range(self) -> tuple[float, float] | None:
        with self._lock:
            if not self._frames:
                return None
            return self._frames[0][0], self._frames[-1][0]
