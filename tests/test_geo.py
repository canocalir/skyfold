import pytest

from skyfold import geo


def test_haversine_and_destination_agree():
    lat, lon = geo.destination(37.77, -122.42, 45.0, 100.0)
    assert geo.haversine_km(37.77, -122.42, lat, lon) == pytest.approx(100.0, rel=1e-6)
    assert geo.bearing_deg(37.77, -122.42, lat, lon) == pytest.approx(45.0, abs=0.01)


def test_ecef_round_trip():
    x, y, z = geo.geodetic_to_ecef(-33.9, 151.2, 0.5)
    lat, lon, h = geo.ecef_to_geodetic(x, y, z)
    assert (lat, lon, h) == (pytest.approx(-33.9), pytest.approx(151.2), pytest.approx(0.5, abs=1e-6))


def test_look_angles_zenith():
    target = geo.geodetic_to_ecef(10.0, 20.0, 500.0)
    az, el, rng = geo.look_angles(10.0, 20.0, 0.0, target)
    assert el == pytest.approx(90.0, abs=1e-6) and rng == pytest.approx(500.0, rel=1e-6)


def test_footprint():
    assert geo.footprint_radius_km(0) == 0
    assert 2200 < geo.footprint_radius_km(420) < 2300
