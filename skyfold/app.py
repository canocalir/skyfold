"""Entry point: wires the configured sources, the store and the web server together."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal

from . import __version__
from .config import Config
from .demo import DEMO_CENTER, DemoFeeder, Simulator, demo_satellites
from .server import App, serve
from .sources import adsb, ais, aprs
from .sources.satellites import SatelliteTracker
from .store import Store

log = logging.getLogger("skyfold")


async def _ticker(store: Store) -> None:
    while True:
        store.tick()
        await asyncio.sleep(1.0)


async def run(cfg: Config) -> None:
    store = Store()
    demo = cfg.demo_mode
    lat, lon = (cfg.lat, cfg.lon) if cfg.lat is not None else (DEMO_CENTER if demo else (None, None))
    observer = None if lat is None else (lat, lon, cfg.alt_m / 1000.0)

    tasks = [_ticker(store)]
    tracker = None
    if observer and (cfg.satellites or demo):
        tracker = SatelliteTracker(
            store,
            observer,
            groups=[] if demo else cfg.tle_groups,
            tle_file=None if demo else cfg.tle_file,
            cache_dir=os.path.join(cfg.data_dir, "tle"),
            min_el=cfg.min_pass_elevation,
        )
    elif cfg.satellites and not observer:
        store.set_source_status("satellites", False, "set SKYFOLD_LAT and SKYFOLD_LON to show satellite passes")

    if demo:
        import time

        sim = Simulator(center=(lat, lon))
        if tracker is not None:
            demo_satellites(tracker, time.time())
        feeder = DemoFeeder(store, sim, tracker)
        feeder.warm_up()
        tasks.append(feeder.run())
        if tracker is not None:
            tasks.append(tracker.run(load=False))
        log.info("demo mode: simulated traffic around %.3f, %.3f", lat, lon)
    else:
        if tracker is not None:
            tasks.append(tracker.run(load=True))
        if cfg.adsb_url:
            tasks.append(adsb.run(store, cfg.adsb_url, cfg.adsb_interval_s))
        if cfg.ais_udp:
            tasks.append(ais.run_udp(store, *cfg.ais_udp))
        if cfg.ais_tcp:
            tasks.append(ais.run_tcp(store, *cfg.ais_tcp))
        if cfg.aprs_kiss:
            tasks.append(aprs.run_kiss(store, *cfg.aprs_kiss))
        if cfg.aprs_log:
            tasks.append(aprs.run_log(store, cfg.aprs_log))

    app = App(
        store,
        demo=demo,
        observer=observer,
        tile_url=cfg.tile_url,
        tile_attribution=cfg.tile_attribution,
        tracker=tracker,
    )
    try:
        httpd = serve(app, cfg.host, cfg.port)
    except OSError as e:
        for t in tasks:
            t.close()
        raise SystemExit(f"skyfold: cannot listen on {cfg.host}:{cfg.port}: {e}") from None
    log.info("skyfold %s on http://%s:%d", __version__, cfg.host, cfg.port)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # not available on Windows
            loop.add_signal_handler(sig, stop.set)
    running = [asyncio.create_task(t) for t in tasks]
    await stop.wait()
    for t in running:
        t.cancel()
    httpd.shutdown()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="skyfold", description="Everything in your sky on one map.")
    p.add_argument("--demo", action="store_true", help="simulated traffic, no receiver needed")
    p.add_argument("--host", help="listen address (default 0.0.0.0)")
    p.add_argument("--port", type=int, help="listen port (default 8080)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"skyfold {__version__}")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(name)s %(message)s")
    cfg = Config.from_env()
    if a.demo:
        cfg.demo = True
    if a.host:
        cfg.host = a.host
    if a.port:
        cfg.port = a.port
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run(cfg))


if __name__ == "__main__":
    main()
