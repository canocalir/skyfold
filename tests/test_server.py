import json
import urllib.request

import pytest

from skyfold.config import Config
from skyfold.demo import DemoFeeder, Simulator, demo_satellites
from skyfold.server import App, serve
from skyfold.sources.satellites import SatelliteTracker
from skyfold.store import Store


@pytest.fixture(scope="module")
def running():
    import time

    store = Store()
    tracker = SatelliteTracker(store, (37.7, -122.4, 0.0))
    demo_satellites(tracker, time.time())
    feeder = DemoFeeder(store, Simulator(), tracker)
    feeder.warm_up(seconds=300, step=5)
    tracker.compute_passes(hours=6)
    app = App(
        store,
        demo=True,
        observer=(37.7, -122.4, 0.0),
        tile_url="https://tiles.example/{z}/{x}/{y}.png",
        tile_attribution="test",
        tracker=tracker,
    )
    httpd = serve(app, "127.0.0.1", 0)
    yield f"http://127.0.0.1:{httpd.server_address[1]}", store
    httpd.shutdown()


def get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, r.headers, r.read()


def test_demo_fills_every_layer(running):
    base, store = running
    _, _, body = get(base + "/api/state")
    d = json.loads(body)
    assert d["demo"] is True
    assert all(d["counts"][k] > 0 for k in ("aircraft", "ship", "aprs", "satellite")), d["counts"]
    ships = [o for o in d["objects"] if o["kind"] == "ship"]
    assert any(o["label"] != o["id"] for o in ships), "static AIS data reached the store"


def test_object_timeline_replay(running):
    base, store = running
    sat = next(o for o in store.objects() if o["kind"] == "satellite")
    _, _, body = get(base + "/api/object?key=" + sat["key"])
    d = json.loads(body)
    assert d["ground_track"] and "passes" in d
    _, _, body = get(base + "/api/timeline")
    t = json.loads(body)
    assert t["activity"] and t["history"]
    _, _, body = get(base + f"/api/replay?t={t['history'][0] + 1}")
    assert json.loads(body)["objects"]


def test_static_and_security(running):
    base, _ = running
    status, headers, body = get(base + "/")
    assert status == 200 and b"skyfold" in body
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    for bad in ("/../pyproject.toml", "/%2e%2e/server.py", "/nope.js"):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(base + bad)
        assert e.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as e:
        get(base + "/api/object?key=aircraft:none")
    assert e.value.code == 404


def test_config_from_env():
    c = Config.from_env({})
    assert c.demo_mode is True
    c = Config.from_env(
        {
            "SKYFOLD_ADSB_URL": "http://x/data/aircraft.json",
            "SKYFOLD_AIS_UDP": ":10110",
            "SKYFOLD_APRS_KISS": "direwolf:8001",
            "SKYFOLD_LAT": "1",
            "SKYFOLD_LON": "2",
            "SKYFOLD_TLE_GROUPS": "stations, weather",
        }
    )
    assert c.demo_mode is False
    assert c.ais_udp == ("0.0.0.0", 10110) and c.aprs_kiss == ("direwolf", 8001)
    assert c.tle_groups == ["stations", "weather"]
    with pytest.raises(ValueError):
        Config.from_env({"SKYFOLD_LAT": "91", "SKYFOLD_LON": "0"})
