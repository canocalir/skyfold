import pytest

from skyfold.sources import aprs
from skyfold.store import Store


def test_uncompressed_with_course_speed_and_altitude():
    r = aprs.parse_packet("N0CALL-9>APRS,WIDE1-1:!4903.50N/07201.75W>088/036Mobile/A=001234")
    assert r["id"] == "N0CALL-9"
    assert r["lat"] == pytest.approx(49.058333, abs=1e-5)
    assert r["lon"] == pytest.approx(-72.029167, abs=1e-5)
    assert r["course"] == 88 and r["speed_kn"] == 36
    assert r["alt_m"] == pytest.approx(1234 * 0.3048)
    assert r["comment"] == "Mobile"
    assert r["symbol_name"] == "Car"


def test_timestamped_position():
    r = aprs.parse_packet("N0CALL>APRS:@092345z4903.50N/07201.75W_Weather")
    assert r["lat"] == pytest.approx(49.0583, abs=1e-3)
    assert r["symbol_name"] == "Weather station"


def test_compressed_position():
    # Example from the APRS 1.0 specification: 49 30' N, 72 45' W.
    r = aprs.parse_packet("N0CALL>APRS:!/5L!!<*e7>7P[")
    assert r["lat"] == pytest.approx(49.5, abs=1e-3)
    assert r["lon"] == pytest.approx(-72.75, abs=1e-3)


def test_mic_e():
    # Destination S32U6T: 33 25.64, 4th char P-Z = north, 5th char digit = no +100 offset, 6th P-Z = west.
    # Info bytes: degrees "(" = 12, minutes "_" = 67-60 = 7, hundredths "f" = 74 -> 12 07.74 W.
    r = aprs.parse_packet('N0CALL>S32U6T:`(_fn"Oj/]Mobile')
    assert r["lat"] == pytest.approx(33.42733, abs=1e-4)
    assert r["lon"] == pytest.approx(-12.129, abs=1e-3)
    # Same position in the southern / eastern hemispheres with the +100 longitude offset.
    r = aprs.parse_packet('N0CALL>S325V4:`(_fn"Oj/]')
    assert r["lat"] == pytest.approx(-33.42733, abs=1e-4)
    assert r["lon"] == pytest.approx(112.129, abs=1e-3)


def test_object_and_killed_object():
    r = aprs.parse_packet("N0CALL>APRS:;LEADER   *092345z4903.50N/07201.75W>Event")
    assert r["id"] == "LEADER" and r["lat"] == pytest.approx(49.0583, abs=1e-3)
    assert aprs.parse_packet("N0CALL>APRS:;LEADER   _092345z4903.50N/07201.75W>") is None


def test_non_position_packets_are_ignored():
    assert aprs.parse_packet("N0CALL>APRS::N0CALL-1 :hello{1") is None
    assert aprs.parse_packet("garbage") is None
    assert aprs.parse_packet("N0CALL>APRS:>status text") is None


def test_kiss_ax25_round_trip_with_escapes():
    line = "N0CALL-7>APRS,WIDE1-1:=4903.50N/07201.75W-Home \xc0\xdb"
    frame = aprs.kiss_encode(aprs.tnc2_to_ax25(line))
    dec = aprs.KissDecoder()
    frames = dec.feed(frame[:5]) + dec.feed(frame[5:])
    assert len(frames) == 1
    assert aprs.ax25_to_tnc2(frames[0]) == line


def test_ingest_and_log_prefix():
    store = Store()
    t = aprs.log_line_to_tnc2("[0.3] N0CALL-5>APRS:!4903.50N/07201.75W-Home")
    assert aprs.ingest_line(store, t)
    assert store.get("aprs:N0CALL-5")["info"]["type"] == "House"


def test_direwolf_csv_log_row():
    import csv

    store = Store()
    line = (
        "0,1700000000,2023-11-14T22:13:20Z,N0CALL-9,N0CALL-9,50(10/9),0,Mic-E,N0CALL-9,/>,"
        "37.77,-122.42,25.0,180,300,,,,,,,On the way"
    )
    assert aprs.ingest_csv_log_row(store, next(csv.reader([line])))
    o = store.get("aprs:N0CALL-9")
    assert o["speed_kn"] == 25.0 and o["alt_m"] == 300 and o["info"]["comment"] == "On the way"
    assert not aprs.ingest_csv_log_row(store, ["chan", "utime"])


def test_log_follower_reads_new_lines(tmp_path):
    import asyncio

    log = tmp_path / "aprs.log"
    log.write_text("N0CALL-1>APRS:!4903.50N/07201.75W-old line is skipped\n")
    store = Store()

    async def scenario():
        task = asyncio.create_task(aprs.run_log(store, str(log)))
        await asyncio.sleep(0.2)
        with log.open("a") as f:
            f.write("[0.4] N0CALL-2>APRS:!4903.50N/07201.75W-new\n")
        await asyncio.sleep(1.5)
        task.cancel()

    asyncio.run(scenario())
    assert store.get("aprs:N0CALL-2") is not None
    assert store.get("aprs:N0CALL-1") is None
