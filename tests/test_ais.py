from skyfold.sources import ais
from skyfold.store import Store


def test_known_type1_sentence():
    # Widely published example position report (type 1).
    m = ais.NmeaAssembler().feed("!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C")
    assert m["type"] == 1
    assert m["mmsi"] == 366053209
    assert abs(m["lat"] - 37.8024) < 0.001
    assert abs(m["lon"] - (-122.3418)) < 0.001
    assert m["speed"] == 0.0


def test_bad_checksum_is_ignored():
    assert ais.NmeaAssembler().feed("!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*00") is None


def test_position_round_trip():
    bits = ais.encode_position(366123456, 37.81234, -122.47654, 12.3, 254.5, 255)
    assert len(bits) == 168
    (line,) = ais.encode_sentences(bits)
    m = ais.NmeaAssembler().feed(line)
    assert m["mmsi"] == 366123456
    assert abs(m["lat"] - 37.81234) < 1e-5 and abs(m["lon"] + 122.47654) < 1e-5
    assert m["speed"] == 12.3 and m["course"] == 254.5 and m["heading"] == 255


def test_multipart_static_round_trip_with_tag_block():
    bits = ais.encode_static(366999001, "Test Vessel", "WAB123", 70, "Oakland", 180)
    assert len(bits) == 424
    lines = ais.encode_sentences(bits, seq=3)
    assert len(lines) == 2
    asm = ais.NmeaAssembler()
    assert asm.feed("\\s:rx1,c:1700000000*00\\" + lines[0]) is None
    m = asm.feed(lines[1])
    assert m["shipname"] == "TEST VESSEL"
    assert m["callsign"] == "WAB123"
    assert m["destination"] == "OAKLAND"
    assert m["shiptype"] == 70 and m["length_m"] == 180


def test_ais_catcher_json_and_store():
    store = Store()
    h = ais.LineHandler(store)
    h.handle(
        '{"class":"AIS","mmsi":211000001,"type":1,"lat":53.5,"lon":9.9,"speed":7.5,"course":90.1,'
        '"heading":511,"status":0}'
    )
    h.handle('{"class":"AIS","mmsi":211000001,"type":5,"shipname":"HARBOUR ONE","shiptype":52}')
    obj = store.get("ship:211000001")
    assert obj["label"] == "HARBOUR ONE"
    assert obj["info"]["ship_type"] == "Tug"
    assert obj["speed_kn"] == 7.5 and obj["course"] == 90.1


def test_static_before_position_waits_for_position():
    store = Store()
    ais.ingest_message(store, {"mmsi": 1, "shipname": "EARLY"})
    assert store.objects() == []
    ais.ingest_message(store, {"mmsi": 1, "lat": 1.0, "lon": 2.0})
    assert store.objects()[0]["label"] == "EARLY"


def test_not_available_values():
    assert ais._sog(1023) is None and ais._cog(3600) is None and ais._hdg(511) is None
    assert ais.ship_type_name(84) == "Tanker" and ais.ship_type_name(0) is None
