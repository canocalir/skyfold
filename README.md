<h1 align="center">skyfold</h1>

<p align="center">
  <b>Everything in your sky, on one map.</b><br>
  Aircraft, ships, APRS stations and satellites from the free decoders you already run,<br>
  in one fast, self-hosted dashboard with a timeline. One command to start.
</p>

<p align="center">
  <a href="https://github.com/canocalir/skyfold/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/canocalir/skyfold/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-blue.svg"></a>
</p>

<p align="center"><img src="docs/demo.gif" alt="skyfold in demo mode: aircraft, ships and APRS stations moving around a bay, with the timeline below" width="900"></p>

## Why

If you run an SDR you probably have three or four web pages open: tar1090 for aircraft, the
AIS-catcher page for ships, something for APRS, and a pass predictor for satellites. skyfold
puts all of them on one map, with one list, one search box and one timeline.

- **One map, four layers.** Aircraft (ADS-B), ships (AIS), APRS stations and satellites, each
  with its own colour, icon, heading and short trail. Toggle layers with one tap.
- **Timeline.** The past hour shows how busy your sky was. Drag it to **replay** any moment.
  The next 12 hours show **satellite passes** over your location; tap a pass to jump to it.
- **Satellites done right.** SGP4 positions from public CelesTrak element sets, footprint,
  ground track, azimuth, elevation and range from your receiver, next passes.
- **Fast and light.** Python standard library plus one small dependency. No database, no
  build step, no tracking.
- **Looks good everywhere.** Dark and light themes, 320 px phones to 4K screens, landscape
  phones, keyboard navigation (`/` to search, `Esc` to close, arrow keys on the timeline).
- **Demo mode.** No hardware? It starts with simulated traffic, so you can try it in a minute.

| Dark | Light | Phone |
|---|---|---|
| <img src="docs/screenshot-dark.png" alt="Dark theme with an aircraft selected" width="400"> | <img src="docs/screenshot-light.png" alt="Light theme with a satellite, its footprint and ground track" width="400"> | <img src="docs/screenshot-mobile.png" alt="Phone layout" width="160"> |

## Works with

- **Decoders:** readsb, dump1090-fa, tar1090, ultrafeeder (ADS-B, 1090 MHz) · AIS-catcher (AIS, 162 MHz) · Direwolf (APRS, 144.800 / 144.390 MHz) · CelesTrak TLEs (satellites)
- **Radios:** any SDR those decoders support: RTL-SDR, NESDR, Airspy, SDRplay RSP, HackRF
- **Hosts:** Raspberry Pi (arm64), any Linux box, Docker / Docker Compose

## Quick start

```sh
git clone https://github.com/canocalir/skyfold.git
cd skyfold
docker compose up
```

Open <http://localhost:8080>. With no decoder configured, skyfold runs in **demo mode** (a
"Demo" badge shows in the top bar).

Without Docker (Python 3.10 or newer):

```sh
pip install -r requirements.txt
python -m skyfold --demo
```

## Connect your decoders

Everything is configured with environment variables (in `compose.yaml` or your shell). Set any
of them and demo mode switches off.

| Variable | Example | What it does |
|---|---|---|
| `SKYFOLD_LAT`, `SKYFOLD_LON` | `52.52`, `13.40` | Your receiver location. Needed for satellite passes and distances. |
| `SKYFOLD_ALT_M` | `40` | Receiver height above sea level in metres. |
| `SKYFOLD_ADSB_URL` | `http://192.0.2.10/tar1090/data/aircraft.json` | readsb / dump1090 / tar1090 `aircraft.json`: a URL or a file path. |
| `SKYFOLD_AIS_UDP` | `0.0.0.0:10110` | Listen for AIS-catcher NMEA or JSON over UDP. |
| `SKYFOLD_AIS_TCP` | `192.0.2.10:10111` | Or read NMEA / JSON lines from a TCP server. |
| `SKYFOLD_APRS_KISS` | `192.0.2.10:8001` | Direwolf KISS over TCP. |
| `SKYFOLD_APRS_LOG` | `/logs/direwolf` | Or follow a Direwolf log (`-l` CSV directory) or a file of TNC2 lines. |
| `SKYFOLD_TLE_GROUPS` | `stations,weather,amateur` | CelesTrak groups to track (default shown). |
| `SKYFOLD_TLE_FILE` | `/data/my.tle` | Extra element sets from a local file. |
| `SKYFOLD_SATELLITES` | `0` | Turn the satellite layer off. |
| `SKYFOLD_MIN_PASS_ELEVATION` | `10` | Hide passes lower than this (degrees). |
| `SKYFOLD_TILE_URL`, `SKYFOLD_TILE_ATTRIBUTION` | your tile server | Use other map tiles (see below). |
| `SKYFOLD_DEMO` | `1` / `0` | Force demo mode on or off. |
| `SKYFOLD_PORT` | `8080` | HTTP port. |

### Aircraft: readsb, dump1090, tar1090

Any build that writes `aircraft.json` works. Point skyfold at the URL your map already uses:

```yaml
SKYFOLD_ADSB_URL: "http://192.0.2.10/tar1090/data/aircraft.json"   # or :8080/data/aircraft.json
```

Or mount the file and give its path, for example `/run/readsb/aircraft.json`.

### Ships: AIS-catcher

Send NMEA (or JSON) to skyfold over UDP, and publish the port in `compose.yaml`:

```sh
AIS-catcher -u 192.0.2.30 10110            # NMEA
AIS-catcher -u 192.0.2.30 10110 JSON on    # or JSON
```

```yaml
SKYFOLD_AIS_UDP: "0.0.0.0:10110"
```

Any other decoder that outputs `!AIVDM` sentences (rtl_ais, a hardware receiver behind a TCP
bridge) works too. skyfold decodes message types 1, 2, 3, 5, 18, 19, 21 and 24, joins
multi-part messages and skips tag blocks.

### APRS: Direwolf

Direwolf has a KISS TCP server on port 8001 by default (`KISSPORT 8001` in `direwolf.conf`):

```yaml
SKYFOLD_APRS_KISS: "192.0.2.10:8001"
```

skyfold parses uncompressed, compressed and Mic-E positions, objects and items, course, speed
and altitude. It only listens and never transmits.

### Satellites

Set your location and pick CelesTrak groups such as `stations`, `weather`, `amateur`, `noaa`
or `starlink` (large). Element sets are cached in `/data` and refreshed at most every 12 hours.

### Decoders on the same machine

Inside Docker, `localhost` is the container. Use your machine's LAN address, or add
`network_mode: host` to the service in `compose.yaml` (Linux).

## Map tiles

By default skyfold uses the standard [OpenStreetMap](https://www.openstreetmap.org/copyright)
tiles with attribution. That is fine for a personal dashboard. For anything heavier, follow the
[OSM tile usage policy](https://operations.osmfoundation.org/policies/tiles/) and point skyfold
at your own tile server, for example:

```yaml
SKYFOLD_TILE_URL: "http://192.0.2.10:8081/tile/{z}/{x}/{y}.png"
SKYFOLD_TILE_ATTRIBUTION: "&copy; OpenStreetMap contributors"
```

The dark theme is drawn from the same tiles, so you only need one tile source.

## HTTP API

Read-only JSON, handy for your own scripts:

| Endpoint | Returns |
|---|---|
| `GET /api/state` | every object on the map, counts and source health |
| `GET /api/object?key=aircraft:abc123` | one object with its trail (satellites: ground track and next passes) |
| `GET /api/timeline` | activity over the past hour and upcoming satellite passes |
| `GET /api/replay?t=<unix time>` | positions at a past moment (up to one hour back) |
| `GET /healthz` | liveness |

## How it works

```
readsb aircraft.json ─┐
AIS-catcher UDP/TCP  ─┤                ┌─> /api/*  ─> browser (Leaflet map, list, timeline)
Direwolf KISS / log  ─┼─> parsers ─> store (in memory: tracks, trails, 1 h replay)
CelesTrak TLE + SGP4 ─┘
```

Demo mode does not take a shortcut: the simulator writes a real `aircraft.json` document, real
AIVDM sentences and real KISS frames, and they go through the same parsers as live data.

skyfold keeps everything in memory. Nothing is written to disk except the satellite
element-set cache.

## Security

skyfold has no login and is meant for your home network. Don't expose it to the internet as it
is: put it behind a reverse proxy with authentication, or use a VPN. It never transmits on
radio and only reads from your decoders.

## FAQ

**Can I see aircraft and ships on the same map?** Yes. Point skyfold at your ADS-B decoder
(`aircraft.json`) and your AIS-catcher output, and both appear on one map with one search box.

**Does it replace tar1090 or AIS-catcher?** No. It reads their output. Keep them running; skyfold
is the combined view on top.

**Does it work on a Raspberry Pi?** Yes. It needs Python 3.10+ and one small dependency, no
database and no build step.

**Does it send my data anywhere?** No. It only downloads satellite element sets from CelesTrak
and map tiles from the tile server you configure. No analytics, no tracking.

**Can I try it without an SDR?** Yes. With no decoders configured it starts in demo mode with
simulated traffic.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Third-party software and data are listed in
[THIRD_PARTY.md](THIRD_PARTY.md).

## Licence

[MIT](LICENSE) © Can Berk Öcalir
