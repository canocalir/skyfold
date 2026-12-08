"""Small geodesy helpers: distances, bearings and the frame changes used for satellite look angles."""

from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088
WGS84_A = 6378.137  # km
WGS84_F = 1 / 298.257223563
WGS84_E2 = WGS84_F * (2 - WGS84_F)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from point 1 to point 2, degrees clockwise from north."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def destination(lat: float, lon: float, bearing: float, dist_km: float) -> tuple[float, float]:
    """Point reached from (lat, lon) after dist_km along an initial bearing."""
    d = dist_km / EARTH_RADIUS_KM
    b = math.radians(bearing)
    p1, l1 = math.radians(lat), math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), (math.degrees(l2) + 540.0) % 360.0 - 180.0


def julian_date(unix_ts: float) -> float:
    return unix_ts / 86400.0 + 2440587.5


def gmst_rad(unix_ts: float) -> float:
    """Greenwich mean sidereal time (IAU 1982), radians."""
    jd = julian_date(unix_ts)
    t = (jd - 2451545.0) / 36525.0
    deg = 280.46061837 + 360.98564736629 * (jd - 2451545.0) + 0.000387933 * t * t - t * t * t / 38710000.0
    return math.radians(deg % 360.0)


def teme_to_ecef(r: tuple[float, float, float], unix_ts: float) -> tuple[float, float, float]:
    """Rotate a TEME position (km) into an Earth-fixed frame (polar motion ignored)."""
    g = gmst_rad(unix_ts)
    c, s = math.cos(g), math.sin(g)
    x, y, z = r
    return c * x + s * y, -s * x + c * y, z


def ecef_to_geodetic(x: float, y: float, z: float) -> tuple[float, float, float]:
    """ECEF (km) to WGS84 latitude, longitude (degrees) and height (km)."""
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - WGS84_E2))
    h = 0.0
    for _ in range(6):
        sl = math.sin(lat)
        n = WGS84_A / math.sqrt(1 - WGS84_E2 * sl * sl)
        h = p / math.cos(lat) - n
        lat = math.atan2(z, p * (1 - WGS84_E2 * n / (n + h)))
    return math.degrees(lat), math.degrees(lon), h


def geodetic_to_ecef(lat: float, lon: float, h_km: float = 0.0) -> tuple[float, float, float]:
    p, lam = math.radians(lat), math.radians(lon)
    n = WGS84_A / math.sqrt(1 - WGS84_E2 * math.sin(p) ** 2)
    return (
        (n + h_km) * math.cos(p) * math.cos(lam),
        (n + h_km) * math.cos(p) * math.sin(lam),
        (n * (1 - WGS84_E2) + h_km) * math.sin(p),
    )


def look_angles(
    obs_lat: float, obs_lon: float, obs_h_km: float, target_ecef: tuple[float, float, float]
) -> tuple[float, float, float]:
    """Azimuth (deg), elevation (deg) and slant range (km) from an observer to an ECEF point."""
    ox, oy, oz = geodetic_to_ecef(obs_lat, obs_lon, obs_h_km)
    dx, dy, dz = target_ecef[0] - ox, target_ecef[1] - oy, target_ecef[2] - oz
    p, lam = math.radians(obs_lat), math.radians(obs_lon)
    sp, cp, sl, cl = math.sin(p), math.cos(p), math.sin(lam), math.cos(lam)
    east = -sl * dx + cl * dy
    north = -sp * cl * dx - sp * sl * dy + cp * dz
    up = cp * cl * dx + cp * sl * dy + sp * dz
    rng = math.sqrt(dx * dx + dy * dy + dz * dz)
    az = (math.degrees(math.atan2(east, north)) + 360.0) % 360.0
    el = math.degrees(math.asin(max(-1.0, min(1.0, up / rng)))) if rng else 90.0
    return az, el, rng


def footprint_radius_km(alt_km: float) -> float:
    """Ground radius of the area that sees a satellite above the horizon."""
    if alt_km <= 0:
        return 0.0
    return EARTH_RADIUS_KM * math.acos(EARTH_RADIUS_KM / (EARTH_RADIUS_KM + alt_km))
