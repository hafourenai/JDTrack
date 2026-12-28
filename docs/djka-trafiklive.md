# DJKA playlist review

Run from the JDTrack root in PowerShell. The CLI never connects to a database, runs migrations, changes the active registry or downloads video segments. It makes no requests unless you pass `--live`.

## Review candidates

```powershell
$python = '.\.venv\Scripts\python.exe'
$url = 'https://trafik.live/api/djka/manggarai-602/stream.m3u8'
& $python -m scripts.probe_djka_trafiklive --url $url
& $python -m scripts.probe_djka_trafiklive --input candidates.csv --output-json review.json --output-sql review.sql
& $python -m scripts.probe_djka_trafiklive --input candidates.json --output-json review.json
```

Use separate input and output files. Supply only verified metadata. The script cannot verify the provenance of submitted coordinates. CSV example with unknown fields left blank

```csv
slug,name,lat,lon,location,featured,coordinate_source,corridor,zone
manggarai-602,,,,,false,,,
```

Equivalent JSON

```json
[{"slug":"manggarai-602","featured":false}]
```

A row can use `url` instead of `slug`. JSON also accepts a list of URL or slug strings. Use lowercase ASCII letters, digits and single separating hyphens. Input URLs must match the exact HTTPS endpoint pattern in the example. No credentials, query, fragment, port, alias or redirect is accepted. Remove duplicates. The batch is validated before probing.

- `_review` records all candidates, including provenance, `needs_coordinates`, `needs_name`, and probe diagnostics. Never infer a station name, corridor or location from a slug.
- `providers` and `cameras` match the JDTrack JSON loader. Only named entries with both coordinates are eligible. Missing corridor and zone are empty strings. Every exported row has `enabled=false`. Featured defaults to false. Review and authorize activation separately. SQL uses insert-on-conflict-do-nothing for both tables and never updates existing rows. Incomplete candidates generate no camera SQL.
- The report starts at `unchecked`. A valid compatible playlist maps to `standby` for review only. Failed checks map to `degraded`. Neither proves camera availability. Status is not a registry column.

## Optional network checks

Only after checking permission and applicable terms, choose one command. The example endpoint returned HTTP 403 during development. Do not retry blocked requests or attempt to imitate a browser or authorized client.

```powershell
& $python -m scripts.probe_djka_trafiklive --url $url --live --timeout 5
& $python -m scripts.probe_djka_trafiklive --input candidates.csv --live --robots --delay 3 --output-json review.json
```

The CLI uses one request at a time with a two-second default delay (minimum one), a five-second HTTP timeout, public DNS validation, TLS verification and a 512 KiB response limit. It identifies itself as JDTrack. Optional `--robots` checks robots.txt first, honors disallow and crawl delay, and stops on unavailable policy except 404. A 401, 403 or 429 stops probing without retries. Exit codes are 0 for dry run or successful checks, 1 for incomplete live checks and 2 for input or output errors.

The probe checks HLS MIME, header, master variants or media segments and compatibility with JDTrack's manifest rewriter. It does not follow child playlists. Optional `--head` issues one HEAD for the first compatible media segment, with no GET fallback. An unsupported HEAD is inconclusive. Query parameters may signal expiring links. Reports show only a query flag and observed external hostnames, never signed child URLs. A redirect or HTML response cannot establish required headers, Referer, ownership or camera status. Confirm these directly with the operator.

## Registry and proxy audit

[Migration 002](../db/migrations/002_cctv_registry.sql) defines the following columns. [Migration 004](../db/migrations/004_cctv_featured.sql) ensures the featured column and its false default. Columns are required unless marked nullable.

| Table | Columns and constraints |
| --- | --- |
| cctv_providers | provider_id text PK, name text, source_type text (kemenhub, atcs_dishub, toll_operator, other), cors_policy text default unknown, referer_required boolean default false, tos_note text default empty |
| cctv_cameras | camera_id text PK, provider_id text FK, name text, corridor text, zone text, geom geometry(Point,4326) in longitude/latitude order, bearing real nullable [0,360), delivery_mode text (direct, proxy_snapshot, proxy_hls, embed), stream_type text (hls, snapshot), upstream_stream_url text nullable, upstream_snapshot_url text nullable, referer_header text nullable, poll_ttl_sec smallint 1–300 default 8, enabled boolean default true, featured boolean default false |

Provider IDs follow existing names such as `atcs_depok` and `kemenhub_rttmc`. The new `djka_trafiklive` uses `other` because the intermediary's official affiliation is unverified. Camera IDs use `cam-djka-<slug>`. Delivery is `proxy_hls` with stream type `hls`. The Python camera model defaults featured to true, so the exporter sets it explicitly.

[Proxy](../backend/api/cctv.py) and [URL validation](../backend/cctv_security.py) use enabled registry entries and public HTTP(S) addresses, with no global hostname allowlist. No additional host switch is needed. Credentials, local addresses, non-public DNS answers and redirects are rejected. HLS index and nested playlists rewrite URI attributes and URI lines to camera-specific playlist or segment paths confined to the stream directory. Allowed suffixes are .ts, .m4s, .mp4, .aac, .m3u8, .vtt and .key. The proxy retains per-key locks, two-second manifest caching, sanitized errors and eight concurrent fetches. The probe adds exact-host and path constraints of its own.

[Health worker](../backend/workers/cctv_health.py) checks enabled curated cameras. DJKA skips mock checks and validates only the playlist, with no Depok session or transcoder actions. A compatible response within 2 seconds maps to online, slower responses to degraded. Failures one and two are degraded, then offline with exponential backoff capped at 30 minutes. Access denial stops DJKA for the rest of that cycle. The catalog maps online to live by default. This measures playlist reachability only and cannot establish fresh video. Depok's special 404 standby handling is unchanged.

Before public use, confirm redistribution rights, any required attribution, authorized access, uptime expectations and hosting-region reachability. A third-party playlist can disappear, change hosts or expire. Estimate EC2/VPS outbound transfer from stream bitrate × concurrent viewers × viewing time and budget for egress. Manifest caching does not eliminate segment traffic. No camera is seeded by this workflow.

See [Strategi sumber resmi dan draf PPID](cctv-official-source-strategy.md) for exact-host and provider options and current portal checks.
