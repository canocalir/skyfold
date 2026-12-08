# Contributing to skyfold

Thanks for helping! Bug reports, decoder formats and UI polish are all welcome.

## Run it locally

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m skyfold --demo          # http://localhost:8080
```

The front end is plain HTML, CSS and JavaScript in `skyfold/web/`. There is no build step:
edit and reload.

## Before you open a pull request

```sh
ruff check . && ruff format --check .
node --check skyfold/web/app.js
pytest -q
```

CI runs the same commands on Python 3.10, 3.12 and 3.13 and builds the Docker image.

## Guidelines

- **Keep it light.** The server is the Python standard library plus `sgp4`. New runtime
  dependencies need a good reason and a permissive licence (MIT, BSD, Apache-2.0 or ISC); add
  them to `THIRD_PARTY.md`.
- **Add a test for every parser change.** Use made-up callsigns (`N0CALL`), identifiers and
  the documentation IP ranges (`192.0.2.0/24`). Do not commit real captures of other people's
  traffic.
- **Responsive and accessible UI.** Check 320 px to 1920 px wide and a landscape phone, keep tap
  targets at 44 px, and keep both themes readable. `scripts/shoot.py --check` reports
  horizontal overflow at common sizes.
- **Read-only.** skyfold only listens. It never transmits, and it never sends anything to a
  decoder except opening the connection.
- New decoder? Put it in `skyfold/sources/`, report its health with
  `store.set_source_status()`, and never let a bad line crash the loop.

## Screenshots

Start demo mode and a headless Chrome with remote debugging, then:

```sh
python3 scripts/shoot.py --url http://127.0.0.1:8080 --cdp 127.0.0.1:9222 --out docs --frames 24
```

## Code of conduct

Be kind and assume good intent. Harassment of any kind is not tolerated.
