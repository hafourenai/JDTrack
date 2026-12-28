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
