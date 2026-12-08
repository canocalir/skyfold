"""Settings from environment variables (all optional). See the README for the full list."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

OSM_TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'


def _hostport(value: str, default_host: str = "127.0.0.1") -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    return (host or default_host), int(port)


def _bool(value: str | None) -> bool | None:
    if value is None or value == "":
        return None
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    host: str = "0.0.0.0"
    port: int = 8080
    demo: bool | None = None  # None = automatic (demo when no source is configured)
    lat: float | None = None
    lon: float | None = None
    alt_m: float = 0.0
    adsb_url: str | None = None
    adsb_interval_s: float = 1.0
    ais_udp: tuple[str, int] | None = None
    ais_tcp: tuple[str, int] | None = None
    aprs_kiss: tuple[str, int] | None = None
    aprs_log: str | None = None
    satellites: bool = True
    tle_groups: list[str] = field(default_factory=lambda: ["stations", "weather", "amateur"])
    tle_file: str | None = None
    min_pass_elevation: float = 10.0
    tile_url: str = OSM_TILES
    tile_attribution: str = OSM_ATTRIBUTION
    data_dir: str = "./data"

    @property
    def has_sources(self) -> bool:
        return any([self.adsb_url, self.ais_udp, self.ais_tcp, self.aprs_kiss, self.aprs_log])

    @property
    def demo_mode(self) -> bool:
        return self.demo if self.demo is not None else not self.has_sources

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        e = os.environ if env is None else env
        c = cls()
        g = e.get
        if g("SKYFOLD_HOST"):
            c.host = g("SKYFOLD_HOST")
        if g("SKYFOLD_PORT"):
            c.port = int(g("SKYFOLD_PORT"))
        c.demo = _bool(g("SKYFOLD_DEMO"))
        if g("SKYFOLD_LAT") and g("SKYFOLD_LON"):
            c.lat, c.lon = float(g("SKYFOLD_LAT")), float(g("SKYFOLD_LON"))
            if not (-90 <= c.lat <= 90 and -180 <= c.lon <= 180):
                raise ValueError("SKYFOLD_LAT/SKYFOLD_LON out of range")
        if g("SKYFOLD_ALT_M"):
            c.alt_m = float(g("SKYFOLD_ALT_M"))
        c.adsb_url = g("SKYFOLD_ADSB_URL") or None
        if g("SKYFOLD_ADSB_INTERVAL"):
            c.adsb_interval_s = max(0.5, float(g("SKYFOLD_ADSB_INTERVAL")))
        if g("SKYFOLD_AIS_UDP"):
            c.ais_udp = _hostport(g("SKYFOLD_AIS_UDP"), "0.0.0.0")
        if g("SKYFOLD_AIS_TCP"):
            c.ais_tcp = _hostport(g("SKYFOLD_AIS_TCP"))
        if g("SKYFOLD_APRS_KISS"):
            c.aprs_kiss = _hostport(g("SKYFOLD_APRS_KISS"))
        c.aprs_log = g("SKYFOLD_APRS_LOG") or None
        sats = _bool(g("SKYFOLD_SATELLITES"))
        if sats is not None:
            c.satellites = sats
        if g("SKYFOLD_TLE_GROUPS") is not None:
            c.tle_groups = [x.strip() for x in g("SKYFOLD_TLE_GROUPS", "").split(",") if x.strip()]
        c.tle_file = g("SKYFOLD_TLE_FILE") or None
        if g("SKYFOLD_MIN_PASS_ELEVATION"):
            c.min_pass_elevation = float(g("SKYFOLD_MIN_PASS_ELEVATION"))
        if g("SKYFOLD_TILE_URL"):
            c.tile_url = g("SKYFOLD_TILE_URL")
            c.tile_attribution = g("SKYFOLD_TILE_ATTRIBUTION", "")
        if g("SKYFOLD_DATA_DIR"):
            c.data_dir = g("SKYFOLD_DATA_DIR")
        return c
