# JDTrack staging deployment (Ubuntu / low-disk VPS)

## Prepare the host

Install Docker Engine and the Compose plugin. Keep the application under a directory with enough free disk for the PostGIS volume and image layers. Create `.tmp` as UID 1000 writable by the backend user, and create `data/static`.

```sh
git clone --depth 1 --branch staging https://github.com/hafourenai/JDTrack.git jdtrack
cd jdtrack
cp .env.staging.example .env.staging
chmod 600 .env.staging
mkdir -p .tmp data/static
sudo chown 1000:1000 .tmp
```

Edit `.env.staging`: set a strong `POSTGRES_PASSWORD`, the TomTom key if enabled, and allowed CORS origin(s). Keep the actual `.env.staging`, Depok session/cookie JSON, and CCTV candidate files off Git. Always pass `--env-file .env.staging -f compose.staging.yml` to `docker compose` on EC2; the services also read `.env.staging`.

## Build and start

```sh
docker compose --env-file .env.staging -f compose.staging.yml build api
docker builder prune -af
docker compose --env-file .env.staging -f compose.staging.yml up -d
docker compose --env-file .env.staging -f compose.staging.yml ps
df -h /
docker stats --no-stream
```

The API is bound only to `127.0.0.1:8000`; expose it through Cloudflare Tunnel or another authenticated/controlled reverse proxy. Container memory ceilings total about 2.25 GiB, including a 640 MiB allowance for `transit_simulator`. Postgres is bound to loopback port 5433; Redis is internal to the Compose network.

## Seed data

Load the transit schema/data into Postgres using the project's existing database loader or a compressed `pg_dump` produced from the source database. Copy only `manifest.json`, the referenced `core-*.json` and `patterns-*.json` to `data/static` when crowd matching is needed; `rest-*.json` is not required by the crowd index. On an existing Postgres volume, apply the idempotent CCTV migration, re-import the curated registry, and restart the API and health worker:

```sh
docker compose --env-file .env.staging -f compose.staging.yml exec -T db psql -v ON_ERROR_STOP=1 -U transit -d transit < db/migrations/004_cctv_featured.sql
docker compose --env-file .env.staging -f compose.staging.yml exec -T api python -m scripts.seed_cctv_registry --input data/cctv_registry.json --import-db
docker compose --env-file .env.staging -f compose.staging.yml restart api cctv_health
curl -fsS 'http://127.0.0.1:8000/api/cctv/cameras?all=true'
```

Upload fresh Depok session files to `.tmp/depok_session.json` and `.tmp/depok_cookies.json` with restrictive permissions. Do not place them in the repository or image. If the upstream is IP-bound, configure `DEPOK_PROXY_URL` only after arranging a trusted SOCKS5/HTTP proxy and installing the runtime SOCKS extra (already in `requirements.server.txt`).

## Frontend on Vercel

Set the project Root Directory to `frontend`. Add `NEXT_PUBLIC_API_URL=https://<public-api-host>` and optionally `NEXT_PUBLIC_WS_URL=wss://<public-api-host>/api/live` to the Vercel environment(s), then redeploy (these values are embedded during the frontend build). The API `.env.staging` must permit the exact Vercel origin in `CORS_ORIGINS`, or use a restrictive pattern such as `^https://.*\\.vercel\\.app$` in `CORS_ORIGIN_REGEX`.

## Verify

```sh
curl -fsS http://127.0.0.1:8000/health
curl -i -H 'Origin: https://jdtrack-preview.vercel.app' http://127.0.0.1:8000/api/cctv/cameras
docker compose --env-file .env.staging -f compose.staging.yml logs --tail=100 api cctv_health
```

Check the browser network panel for REST, HLS and `wss://.../api/live`. Monitor disk and memory regularly; avoid `docker system prune --volumes` unless the database volume is backed up.

## Remove unaudited timetable data from an existing VPS

The runtime already excludes unaudited schedules. This procedure also removes
their timetable rows from the active static bundle and from PostGIS. It keeps
routes, stops, patterns, traffic corridors, CCTV, crowd and GPS data. Do not
remove the database volume or flush Redis. The raw source files remain local
review inputs, not live timetables.

Run from the existing checkout (preserve its directory/Compose project and
populated .env.staging). Check git status before switching branches. If the VPS
has a staging-only shallow clone, explicitly fetch main:

```sh
git status --short
git fetch origin main:refs/remotes/origin/main
git switch main || git switch --track -c main origin/main
git pull --ff-only origin main
```

Use the same shell for the following steps. Make a private, verified PostGIS
backup before applying the additive schema migration or deleting any rows.

```sh
dc() { docker compose --env-file .env.staging -f compose.staging.yml "$@"; }
umask 077
BACKUP="$HOME/jdtrack-schedule-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 "$BACKUP"
dc exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$BACKUP/postgis.dump"
dc exec -T db pg_restore --list < "$BACKUP/postgis.dump" > "$BACKUP/postgis.list"
test -s "$BACKUP/postgis.list"
dc exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < db/migrations/005_schedule_provenance.sql
dc build api
dc run --rm --no-deps api python -m scripts.clean_schedule_data database
```

Stop if any command fails. Review the dry-run result before deletion. Build a
clean static bundle from the VPS's existing geometry; this also handles the
core/patterns-only seed described above.

```sh
dc run --rm --no-deps --user "$(id -u):$(id -g)" -v "$PWD/data:/cleanup" api \
  python -m scripts.clean_schedule_data static --source /cleanup/static --output /cleanup/static-cleaned
```

Only after successful backup, migration, dry-run and static build:

```sh
dc stop transit_simulator
dc run --rm --no-deps api python -m scripts.clean_schedule_data database --apply
dc run --rm --no-deps api python -m scripts.clean_schedule_data database
mv data/static "$BACKUP/static"
mv data/static-cleaned data/static
dc up -d --no-deps --force-recreate api transit_simulator
dc ps
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/api/meta
```

The second database dry-run should report zero rejected trips. If no verified
timetable was imported, scheduled vehicles will disappear; GPS and crowd
telemetry remain eligible. This is expected, not an outage. No fresh official
timetable is generated by the cleanup.

The date-specific, locally reviewed KCI overlay is separate. Only transfer its
generated audited bundle (never the raw HAR or credentials) after checking
permission to republish the source and accepting its partial, date-limited
coverage. Use the existing compose.kci-snapshot.yml override for both API and
simulator, as documented in kci-manual-pilot.md. On a later service day an
expired overlay will not repeat its trips.
