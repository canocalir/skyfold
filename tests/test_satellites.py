import time

import pytest

from skyfold import geo
from skyfold.sources import satellites as sats
from skyfold.store import Store

# A historical ISS element set (epoch 2008), the classic example from the TLE format documentation.
TLE = """ISS (ZARYA)
1 25544U 98067A   08264.51782528 -.00002182  00000-0 -11606-4 0  2927
2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537
"""


def test_parse_tle_with_and_without_names():
    s = sats.parse_tle(TLE)
    assert len(s) == 1 and s[0].name == "ISS (ZARYA)" and s[0].norad == "25544"
    s2 = sats.parse_tle("\n".join(TLE.splitlines()[1:]))
    assert s2[0].name == "NORAD 25544"


def test_position_is_plausible_at_epoch():
    s = sats.parse_tle(TLE)[0]
    epoch = time.mktime((2008, 9, 20, 12, 25, 40, 0, 0, 0)) - time.timezone
    lat, lon, alt = s.subpoint(epoch)
    assert abs(lat) <= 51.7
    assert 300 < alt < 400


def test_synthetic_satellite_and_passes():
    now = 1_800_000_000.0
    s = sats.synthetic_sat(
        "TESTSAT", 99999, now, inclination_deg=97.5, raan_deg=10, mean_anomaly_deg=0, revs_per_day=15.0
    )
    passes = sats.find_passes(s, 48.0, 16.0, 0.2, now, hours=24)
    assert passes, "a polar orbit is seen several times a day from mid latitudes"
    for p in passes:
        assert p["aos"] < p["tca"] < p["los"]
        assert 0 < p["max_el"] <= 90
        assert p["los"] - p["aos"] < 20 * 60
        e = s.ecef(p["tca"])
        assert geo.look_angles(48.0, 16.0, 0.2, e)[1] == pytest.approx(p["max_el"], abs=0.5)


def test_tracker_publishes_positions_and_track():
    store = Store()
    tr = sats.SatelliteTracker(store, (37.0, -122.0, 0.0))
    now = time.time()
    tr.set_sats([sats.synthetic_sat("A", 90001, now, 51.6, 0, 0, 15.5)])
    assert tr.publish_positions(now) == 1
    obj = store.get("satellite:90001")
    assert 380 < obj["alt_m"] / 1000 < 460
    assert obj["info"]["footprint_km"] > 1000
    assert len(tr.track("90001", now)) > 100


def test_load_uses_fresh_cache(tmp_path, monkeypatch):
    (tmp_path / "tle-stations.txt").write_text(TLE)
    tr = sats.SatelliteTracker(Store(), (0, 0, 0), groups=["stations"], cache_dir=str(tmp_path))

    def no_network(*a, **k):
        raise AssertionError("should not fetch while the cache is fresh")

    monkeypatch.setattr(sats.urllib.request, "urlopen", no_network)
    assert tr.load() == 1
