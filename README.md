# Transit schedule simulator

Backend scaffold for schedule based vehicle estimates. The Jabodetabek fixture is illustrative: its geometry, timings and traffic profiles are not official service information. Simulated positions are labeled as such.

## Local setup

Requires Python 3.11+, PostgreSQL with PostGIS, and Redis. Install dependencies from an approved local wheelhouse if the environment is offline:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --find-links C:\path\to\wheels -e ".[dev]"
Copy-Item .env.example .env
```

The wheelhouse must include build dependencies and all transitive dependencies. The optional `brotli` extra enables precompressed Brotli snapshots; gzip is always produced. Settings are read from environment variables and then from the root `.env`.

For local services, use already available Docker images:

```powershell
docker compose up -d --pull never
.\.venv\Scripts\python.exe -m scripts.build_static_transit --seed-jabodetabek --database-url "postgresql://transit:transit@localhost:5432/transit"
```

The migration runs on the first initialization of the database volume. For an existing database, apply it explicitly:

```powershell
Get-Content db/migrations/001_transit_simulation.sql -Raw | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U transit -d transit
```

Without PostgreSQL, build snapshots with `--seed-jabodetabek` and set `SIM_USE_SNAPSHOTS=1` in `.env` (omit `DATABASE_URL` from the builder environment and arguments). Redis is still required for the API and workers. Both workers can read the snapshots in this mode.

Start each process in a separate terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 --ws-max-size 4096 --ws-max-queue 4
.\.venv\Scripts\python.exe -m backend.workers.traffic_poller
.\.venv\Scripts\python.exe -m backend.workers.transit_simulator
```

Run tests with `.\.venv\Scripts\python.exe -m pytest`. Tests use in-memory storage and require no external services.

## Data and protocol

- `GET /api/meta` returns feed status, counts, version and server time. `connected` reflects the external live feed flag, not whether the simulator is running.
- `GET /api/static/{filename}` serves versioned JSON, with representation-specific ETags, conditional requests and precompressed gzip/Brotli when accepted. The local `manifest.json` maps names to files; versioned filenames are `{core,rest,patterns}-<version>.json`.
- `WS /api/live` sends `hello`, then `feed`. Send `{"type":"view","bbox":[106.75,-6.30,106.90,-6.15],"zoom":12}`. Receive `snap`, then `delta` messages with `vehicles` and `removed` IDs on ticks. Bounds are rounded outward to 0.05 degrees; each span must be at most 0.5 degrees after rounding. Results are capped at 1,000; check `truncated`.
- Redis `vehicles:live_trips` contains vehicle IDs reserved by live ingestion. IDs use `service-date:trip_id`; a future GPS adapter must atomically maintain this set, state, grid and expiry indexes, publish `vehicles:tick`, and set `vehicles:live_feed_connected` while fresh. The scaffold does not ingest GPS itself.
- Service masks use Monday as bit 0 through Sunday as bit 6. Schedule seconds can exceed 86,400 for overnight trips. The GTFS importer accepts weekly calendars and local ZIP files; it rejects calendar exceptions rather than silently applying the wrong schedule. Route type mapping is deliberately basic. Review imported geometry and timing before use.

For a local GTFS feed, run `python -m scripts.build_static_transit --gtfs-zip path/to/feed.zip` with `--database-url` to import to PostGIS. Feed IDs must be unique: existing rows are skipped on conflict, so use a fresh database for a replacement feed. Imported GTFS has no traffic corridors until independently configured. All data must be licensed for the intended use.

## Resource limits

Start with one API process, one simulator and one poller on the specified VPS. Redis is capped at 256 MB in Compose; monitor memory and avoid eviction of live indexes. The API coalesces tick notifications and shares snapshots by quantized viewport. Limit connections with `WS_MAX_CONNECTIONS`; use a reverse proxy with TLS and connection limits in production. Static data is compressed once at build time. Measure real feed size, viewport diversity and Redis latency before increasing limits. The default provider uses an illustrative peak slowdown and makes no external requests; the TomTom class is an unimplemented integration seam.
