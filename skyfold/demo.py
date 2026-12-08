"""Demo mode: simulated aircraft, ships, APRS stations and satellites.

The simulator produces the same wire formats the real decoders do (an ``aircraft.json``
document, AIVDM sentences, KISS frames) and feeds them through the normal parsers, so demo
mode exercises the whole pipeline. All names, callsigns and identifiers are made up.
"""

from __future__ import annotations

import asyncio
import math
import random
import time
from dataclasses import dataclass, field

from . import geo
from .sources import adsb, ais, aprs
from .sources.satellites import SatelliteTracker, synthetic_sat
from .store import Store

# Default demo area: San Francisco Bay (open water, an airport and land in one view).
DEMO_CENTER = (37.70, -122.40)

SHIP_NAMES = [
    "NORTHWIND",
    "HARBOR LARK",
    "SEA FENNEL",
    "PALE HORIZON",
    "CORAL STEP",
    "MERIDIAN BLUE",
    "SALT ORCHID",
    "GREY HERON",
    "LANTERN BAY",
    "KITE RUNNER",
    "OPAL CURRENT",
    "TIDE WALKER",
]
SHIP_KINDS = [(70, "CARGO"), (80, "TANKER"), (60, "FERRY"), (36, "SAIL"), (52, "TUG"), (30, "FISH")]
DESTS = ["OAKLAND", "RICHMOND", "SAN FRANCISCO", "LONG BEACH", "SEATTLE", "HONOLULU", "ALAMEDA"]
AIRLINE_PREFIXES = ["SKF", "FLD", "NBX", "QVA", "TXZ", "WYP"]
SAT_NAMES = ["KESTREL-1", "KESTREL-2", "AURORA FOLD", "TERN-3", "LUMEN SAT", "HALCYON", "VEGA CUBE", "MISTRAL-7"]

# A shipping lane from the open sea through the strait into the bay.
SEA_LANE = [
    (37.55, -123.15),
    (37.78, -122.66),
    (37.808, -122.49),
    (37.818, -122.43),
    (37.81, -122.38),
    (37.77, -122.355),
    (37.70, -122.33),
    (37.62, -122.29),
]
OFFSHORE = (37.35, 37.95, -123.30, -122.62)  # lat0, lat1, lon0, lon1 (open Pacific)
LAND_BOX = (37.55, 38.05, -122.28, -121.75)  # East Bay hills, for APRS stations


@dataclass
class SimAircraft:
    hexid: str
    callsign: str
    lat: float
    lon: float
    alt_ft: float
    gs: float
    track: float
    vrate: float = 0.0
    squawk: str = "1200"
    actype: str = "A320"


@dataclass
class SimShip:
    mmsi: int
    name: str
    callsign: str
    shiptype: int
    dest: str
    lat: float
    lon: float
    speed: float
    course: float
    lane_idx: int | None = None
    lane_dir: int = 1
    length: int = 120


@dataclass
class SimStation:
    call: str
    lat: float
    lon: float
    symbol: str  # table + code
    comment: str
    moving: bool = False
    course: float = 0.0
    speed: float = 0.0
    next_beacon: float = 0.0
    compressed: bool = False
    extra: dict = field(default_factory=dict)


class Simulator:
    def __init__(
        self,
        center: tuple[float, float] = DEMO_CENTER,
        seed: int = 7,
        n_aircraft: int = 28,
        n_ships: int = 12,
        n_stations: int = 14,
    ):
        self.rng = random.Random(seed)
        self.center = center
        self.aircraft: list[SimAircraft] = [self._new_aircraft(initial=True) for _ in range(n_aircraft)]
        self.ships = [self._new_ship(i) for i in range(n_ships)]
        self.stations = [self._new_station(i) for i in range(n_stations)]
        self.t = 0.0
        self._seq = 0

    # ---- aircraft -----------------------------------------------------------------------------------
    def _new_aircraft(self, initial: bool = False) -> SimAircraft:
        r = self.rng
        bearing_in = r.uniform(0, 360)
        dist = r.uniform(10, 160) if initial else r.uniform(150, 180)
        lat, lon = geo.destination(*self.center, bearing_in, dist)
        track = (geo.bearing_deg(lat, lon, *self.center) + r.uniform(-50, 50)) % 360
        alt = r.choice([r.uniform(2500, 9000), r.uniform(18000, 39000), r.uniform(30000, 41000)])
        gs = 180 + (alt / 41000) * 300 + r.uniform(-20, 20)
        prefix = r.choice(AIRLINE_PREFIXES)
        return SimAircraft(
            hexid=f"{r.randrange(0xA00000, 0xAFFFFF):06x}",
            callsign=f"{prefix}{r.randrange(10, 999)}",
            lat=lat,
            lon=lon,
            alt_ft=round(alt, -2),
            gs=gs,
            track=track,
            vrate=r.choice([0, 0, 0, 1200, -1000]),
            squawk=f"{r.randrange(1, 7)}{r.randrange(0, 8)}{r.randrange(0, 8)}{r.randrange(0, 8)}",
            actype=r.choice(["A320", "B738", "A21N", "E75L", "B77W", "C172", "A359"]),
        )

    def _step_aircraft(self, dt: float) -> None:
        for i, a in enumerate(self.aircraft):
            a.track = (a.track + self.rng.uniform(-0.4, 0.4) * dt / 5) % 360
            a.lat, a.lon = geo.destination(a.lat, a.lon, a.track, a.gs * 1.852 * dt / 3600)
            a.alt_ft = min(41000, max(1200, a.alt_ft + a.vrate * dt / 60))
            if (a.vrate > 0 and a.alt_ft >= 36000) or (a.vrate < 0 and a.alt_ft <= 3000):
                a.vrate = 0
            if a.actype == "C172":  # light aircraft stay low and slow
                a.alt_ft = min(a.alt_ft, 9500)
                cruise = 110.0
            else:
                cruise = 180 + (a.alt_ft / 41000) * 300
            a.gs += max(-dt, min(dt, cruise - a.gs))
            if geo.haversine_km(a.lat, a.lon, *self.center) > 190:
                self.aircraft[i] = self._new_aircraft()

    def aircraft_json(self, now: float) -> dict:
        return {
            "now": now,
            "messages": int(self.t * 40),
            "aircraft": [
                {
                    "hex": a.hexid,
                    "flight": f"{a.callsign:<8}",
                    "lat": round(a.lat, 5),
                    "lon": round(a.lon, 5),
                    "alt_baro": int(a.alt_ft),
                    "gs": round(a.gs, 1),
                    "track": round(a.track, 1),
                    "baro_rate": int(a.vrate),
                    "squawk": a.squawk,
                    "t": a.actype,
                    "category": "A1" if a.actype == "C172" else "A3",
                    "seen_pos": round(self.rng.uniform(0, 1.5), 1),
                    "seen": 0.1,
                    "rssi": round(self.rng.uniform(-30, -5), 1),
                }
                for a in self.aircraft
            ],
        }

    # ---- ships ----------------------------------------------------------------------------------------
    def _new_ship(self, i: int) -> SimShip:
        r = self.rng
        st, kind = SHIP_KINDS[i % len(SHIP_KINDS)]
        name = SHIP_NAMES[i % len(SHIP_NAMES)]
        on_lane = i % 2 == 0
        if on_lane:
            idx = r.randrange(0, len(SEA_LANE) - 1)
            f = r.random()
            (la0, lo0), (la1, lo1) = SEA_LANE[idx], SEA_LANE[idx + 1]
            lat, lon = la0 + (la1 - la0) * f, lo0 + (lo1 - lo0) * f
            lane_dir = r.choice([1, -1])
            tgt = SEA_LANE[idx + 1] if lane_dir == 1 else SEA_LANE[idx]
            course = geo.bearing_deg(lat, lon, *tgt)
            lane_idx = idx + 1 if lane_dir == 1 else idx
        else:
            lat, lon = r.uniform(OFFSHORE[0], OFFSHORE[1]), r.uniform(OFFSHORE[2], OFFSHORE[3])
            course, lane_idx, lane_dir = r.uniform(0, 360), None, 1
        speed = {36: 6.0, 30: 8.0, 52: 9.0, 60: 16.0}.get(st, 13.0) + r.uniform(-1.5, 1.5)
        return SimShip(
            mmsi=366000000 + r.randrange(100000, 999999),
            name=name,
            callsign=f"WDX{1000 + i}",
            shiptype=st,
            dest=r.choice(DESTS),
            lat=lat,
            lon=lon,
            speed=speed,
            course=course,
            lane_idx=lane_idx,
            lane_dir=lane_dir,
            length={70: 220, 80: 250, 60: 70}.get(st, 25),
        )

    def _step_ships(self, dt: float) -> None:
        for s in self.ships:
            if s.lane_idx is not None:
                tgt = SEA_LANE[s.lane_idx]
                if geo.haversine_km(s.lat, s.lon, *tgt) < 0.4:
                    nxt = s.lane_idx + s.lane_dir
                    if not 0 <= nxt < len(SEA_LANE):
                        s.lane_dir = -s.lane_dir
                        nxt = s.lane_idx + s.lane_dir
                    s.lane_idx = nxt
                    tgt = SEA_LANE[nxt]
                want = geo.bearing_deg(s.lat, s.lon, *tgt)
                diff = (want - s.course + 540) % 360 - 180
                s.course = (s.course + max(-3 * dt, min(3 * dt, diff))) % 360
            else:
                s.course = (s.course + self.rng.uniform(-0.3, 0.3) * dt) % 360
                la0, la1, lo0, lo1 = OFFSHORE
                if not (la0 < s.lat < la1 and lo0 < s.lon < lo1):
                    s.course = geo.bearing_deg(s.lat, s.lon, (la0 + la1) / 2, (lo0 + lo1) / 2)
            s.lat, s.lon = geo.destination(s.lat, s.lon, s.course, s.speed * 1.852 * dt / 3600)

    def ship_sentences(self, with_static: bool) -> list[str]:
        out = []
        for s in self.ships:
            out += ais.encode_sentences(
                ais.encode_position(
                    s.mmsi, s.lat, s.lon, s.speed, s.course, round(s.course), status=0 if s.speed > 1 else 5
                )
            )
            if with_static:
                self._seq = (self._seq + 1) % 10
                out += ais.encode_sentences(
                    ais.encode_static(s.mmsi, s.name, s.callsign, s.shiptype, s.dest, s.length), seq=self._seq
                )
        return out

    # ---- APRS -------------------------------------------------------------------------------------------
    def _new_station(self, i: int) -> SimStation:
        r = self.rng
        la0, la1, lo0, lo1 = LAND_BOX
        lat, lon = r.uniform(la0, la1), r.uniform(lo0, lo1)
        kinds = [
            ("/>", "On the road", True),
            ("/-", "Home station", False),
            ("/_", "Weather", False),
            ("/#", "Hilltop digi", False),
            ("/[", "Trail walk", True),
            ("/k", "Field day truck", True),
            ("/O", "Balloon flight", True),
        ]
        sym, comment, moving = kinds[i % len(kinds)]
        st = SimStation(
            call=f"DEMO{i + 1}-{r.choice([0, 7, 9, 10])}",
            lat=lat,
            lon=lon,
            symbol=sym,
            comment=comment,
            moving=moving,
            course=r.uniform(0, 360),
            speed={"/>": 35, "/[": 3, "/k": 25, "/O": 20}.get(sym, 0) + r.uniform(0, 5),
            next_beacon=r.uniform(0, 20),
            compressed=i % 3 == 0,
        )
        if sym == "/O":
            st.extra["alt_ft"] = 12000
        return st

    def _step_stations(self, dt: float) -> None:
        la0, la1, lo0, lo1 = LAND_BOX
        for s in self.stations:
            if not s.moving:
                continue
            s.course = (s.course + self.rng.uniform(-4, 4) * dt / 5) % 360
            s.lat, s.lon = geo.destination(s.lat, s.lon, s.course, s.speed * 1.852 * dt / 3600)
            if not (la0 < s.lat < la1 and lo0 < s.lon < lo1):
                s.course = geo.bearing_deg(s.lat, s.lon, (la0 + la1) / 2, (lo0 + lo1) / 2)
            if "alt_ft" in s.extra:
                s.extra["alt_ft"] = min(95000, s.extra["alt_ft"] + 900 * dt / 60)

    def station_packets(self, dt: float) -> list[str]:
        """TNC2 text of the stations that beacon in this step."""
        out = []
        for s in self.stations:
            s.next_beacon -= dt
            if s.next_beacon > 0:
                continue
            s.next_beacon = self.rng.uniform(20, 60) if s.moving else self.rng.uniform(60, 180)
            out.append(f"{s.call}>APSKYF,WIDE1-1,WIDE2-1:{self._position_info(s)}")
        return out

    def _position_info(self, s: SimStation) -> str:
        alt = f"/A={int(s.extra['alt_ft']):06d}" if "alt_ft" in s.extra else ""
        if s.compressed:
            y = round(380926 * (90 - s.lat))
            x = round(190463 * (180 + s.lon))

            def b91(v: int) -> str:
                return "".join(chr(33 + (v // 91**k) % 91) for k in (3, 2, 1, 0))

            if s.moving:
                c = chr(33 + round(s.course / 4) % 90)
                sp = chr(33 + max(0, round(math.log(s.speed + 1) / math.log(1.08))))
                cst = c + sp + chr(33 + 0x18)
            else:
                cst = "  " + chr(33 + 0x18)
            return f"!{s.symbol[0]}{b91(y)}{b91(x)}{s.symbol[1]}{cst}{s.comment}{alt}"

        def dm(v: float, deg_w: int, hemi: str) -> str:
            a = abs(v)
            d = int(a)
            return f"{d:0{deg_w}d}{(a - d) * 60:05.2f}{hemi}"

        lat = dm(s.lat, 2, "N" if s.lat >= 0 else "S")
        lon = dm(s.lon, 3, "E" if s.lon >= 0 else "W")
        ext = f"{round(s.course) % 360 or 360:03d}/{round(s.speed):03d}" if s.moving else ""
        return f"={lat}{s.symbol[0]}{lon}{s.symbol[1]}{ext}{s.comment}{alt}"

    # ---- driver -----------------------------------------------------------------------------------------
    def step(self, dt: float) -> None:
        self.t += dt
        self._step_aircraft(dt)
        self._step_ships(dt)
        self._step_stations(dt)


def demo_satellites(tracker: SatelliteTracker, now: float, seed: int = 7) -> None:
    r = random.Random(seed)
    sats = []
    for i, name in enumerate(SAT_NAMES):
        sats.append(
            synthetic_sat(
                name,
                90001 + i,
                now - 3600,
                inclination_deg=r.choice([51.6, 97.6, 98.7, 82.5, 65.0]),
                raan_deg=r.uniform(0, 360),
                mean_anomaly_deg=r.uniform(0, 360),
                revs_per_day=r.uniform(14.2, 15.6),
            )
        )
    tracker.set_sats(sats)


class DemoFeeder:
    """Pushes simulator output through the real parsers into the store."""

    def __init__(self, store: Store, sim: Simulator, tracker: SatelliteTracker | None = None):
        self.store = store
        self.sim = sim
        self.tracker = tracker
        self.ais = ais.LineHandler(store)
        self.kiss = aprs.KissDecoder()
        self._last_static = -1e9

    def emit(self, now: float, dt: float) -> None:
        self.sim.step(dt)
        adsb.ingest(self.store, self.sim.aircraft_json(now))
        with_static = now - self._last_static > 60
        if with_static:
            self._last_static = now
        if int(now) % 3 == 0 or with_static:
            for line in self.sim.ship_sentences(with_static):
                self.ais.handle(line)
        for text in self.sim.station_packets(dt):
            stream = aprs.kiss_encode(aprs.tnc2_to_ax25(text))
            for frame in self.kiss.feed(stream):
                tnc2 = aprs.ax25_to_tnc2(frame)
                if tnc2:
                    aprs.ingest_line(self.store, tnc2)
        if self.tracker is not None:
            self.tracker.publish_positions(now)

    def warm_up(self, seconds: float = 1800, step: float = 5.0) -> None:
        """Simulate the recent past quickly so the timeline and replay have data at start-up."""
        real_clock = self.store.clock
        start = real_clock() - seconds
        sim_now = start
        self.store.clock = lambda: sim_now
        try:
            while sim_now < start + seconds:
                sim_now += step
                self.emit(sim_now, step)
                self.store.tick()
        finally:
            self.store.clock = real_clock

    async def run(self) -> None:
        for name in ("adsb", "ais", "aprs"):
            self.store.set_source_status(name, True, "demo data")
        last = time.time()
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            self.emit(now, now - last)
            last = now
