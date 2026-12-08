from skyfold.sources import adsb
from skyfold.store import Store

DOC = {
    "now": 1700000000.0,
    "aircraft": [
        {
            "hex": "abc123",
            "flight": "TEST12  ",
            "lat": 51.5,
            "lon": -0.1,
            "alt_baro": 35000,
            "gs": 450.2,
            "track": 270.0,
            "squawk": "7700",
            "emergency": "general",
            "seen_pos": 1.2,
        },
        {"hex": "def456", "lat": 51.4, "lon": -0.2, "alt_baro": "ground", "gs": 12, "seen_pos": 0.5},
        {"hex": "~0a0b0c", "lat": 51.0, "lon": 0.0, "altitude": 1000, "speed": 100, "seen": 2},
        {"hex": "nopos00", "alt_baro": 10000},
        {"hex": "stale01", "lat": 50.0, "lon": 0.0, "seen_pos": 300},
    ],
}


def test_parse():
    rows = {r["id"]: r for r in adsb.parse_aircraft_json(DOC)}
    assert set(rows) == {"abc123", "def456", "0a0b0c"}
    a = rows["abc123"]
    assert a["label"] == "TEST12"
    assert round(a["alt_m"]) == round(35000 * 0.3048)
    assert a["info"]["emergency"] == "general"
    assert rows["def456"]["alt_m"] == 0.0 and rows["def456"]["info"]["on_ground"] is True
    assert rows["def456"]["label"] == "DEF456"
    assert rows["0a0b0c"]["speed_kn"] == 100  # old dump1090 field names


def test_ingest_file(tmp_path):
    import json

    p = tmp_path / "aircraft.json"
    p.write_text(json.dumps(DOC))
    store = Store()
    assert adsb.ingest(store, adsb._read(str(p))) == 3
    assert store.counts()["aircraft"] == 3
