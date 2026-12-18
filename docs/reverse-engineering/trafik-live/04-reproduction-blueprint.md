# Independent reproduction blueprint

This blueprint describes a comparable transit-map architecture built with independently obtained, authorized data. It does not depend on trafik.live's private implementation, bundles, endpoints or assets.

## Core components

1. **Map client:** MapLibre GL with an independently licensed basemap and an accessible sidebar for map, routes and stops.
2. **Transit data adapter:** ingest an authorized static feed (for example, an agency-published GTFS dataset) and, only where permitted, a live vehicle-position feed (for example, an agency-published GTFS-Realtime feed).
3. **Backend API:** normalize agency-specific formats and expose documented endpoints for metadata, route/stop indexes, route geometry, scheduled arrivals and live positions.
4. **Viewport service:** accept validated bounding boxes, cap their geographic span and return only relevant live features.
5. **Client state:** encode center/zoom and selected route in the URL; debounce viewport changes; cache static versioned data separately from short-lived live positions.
6. **Fallback UX:** label data freshness and source. When the live feed is disconnected or empty, keep schedules and route geometry available and make the stale/live boundary explicit.

## Suggested independent data model

```text
Agency(id, name, timezone, feed_url, attribution)
Route(id, agency_id, short_name, long_name, mode, color, direction_ids[])
Stop(id, agency_id, name, latitude, longitude, parent_station_id?)
Trip(id, route_id, direction_id, service_id, shape_id)
StopTime(trip_id, stop_id, stop_sequence, arrival_time, departure_time)
ShapePoint(shape_id, sequence, latitude, longitude)
VehiclePosition(vehicle_id, trip_id?, route_id?, latitude, longitude,
                bearing?, speed?, observed_at, source_timestamp)
FeedStatus(source_id, connected, last_success_at, entity_count, error_code?)
```

Keep scheduled facts and realtime observations separate. Every response should carry an `observedAt`/`validUntil` or dataset version so clients can show freshness accurately.

## API sketch

These are proposed contracts, not observed trafik.live schemas:

- `GET /api/v1/meta` → dataset version, service health, feed freshness and source attribution.
- `GET /api/v1/routes?mode=bus` → route summaries and service status.
- `GET /api/v1/routes/{routeId}` → directions, geometry reference and stop sequence.
- `GET /api/v1/stops/{stopId}/arrivals` → scheduled and authorized realtime arrivals, clearly distinguished.
- `GET /api/v1/vehicles?bbox=minLon,minLat,maxLon,maxLat` → bounded GeoJSON or JSON features.

Use a documented feed protocol for updates (polling with validators, SSE or WebSocket) only when the authorized source supports it. Include heartbeat, reconnect/backoff, freshness limits, compression and message versioning where appropriate. Keep per-client request volume within source terms.

## UI and performance plan

- Render route geometry and stop points as MapLibre sources/layers; cluster dense stops at low zoom.
- Apply category and route selection locally when datasets are modest; use the current viewport only for live-position requests.
- Debounce map movement and cancel stale viewport fetches. Cache immutable route/schedule data by feed version; give realtime data a short explicit TTL.
- On errors, preserve usable static content and expose a non-alarming freshness state. Avoid animating simulated positions as if they were live.
- Make the nearby-stops feature opt-in and explain whether location is processed locally or sent to a service.
- Treat consent, analytics and location as separate choices. Do not infer or collect a user's approximate location unless the product clearly asks and the data flow matches the disclosure.

## Risks and dependencies

- Confirm feed licensing, attribution, update cadence, permitted redistribution and rate limits before ingestion.
- OpenStreetMap data and any selected tile provider have separate attribution, usage and caching requirements.
- GTFS schedules do not imply live vehicle positions. Communicate schedule estimates as estimates.
- Validate bboxes and cap result size to avoid expensive broad queries; apply caching and service-side rate controls.
- Avoid copying target source, UI artwork, branding, exact wording or undocumented private API data. Recreate the general transit-map capability with original code and lawful data.
- Do not promise CCTV unless a provider's public access terms, stream format and user privacy requirements are established.

## Evidence ledger and next verification steps

Verified facts now include the static JSON schemas/joins, gzip HTTP headers and decoded body sizes, same-origin bus WebSocket protocol from bundle and REA frames, MapLibre tile/style/layer code, aircraft feed, and schedule fallback. Remaining unknowns include the framework identity, upstream feed provider, WebSocket handshake response headers, a nonempty live bus frame, CCTV stream URL/transport, and exact headless filter rule. Keep the independent architecture below tied to authorized inputs rather than the target's undocumented service contracts.

## REA verification update (2026-12-18)

**[TERVERIFIKASI LIVE]** REA MCP tools are active and a browser scenario plus retained evidence export completed. The controlled headless browser received HTTP 403 from the root page; response headers identify Cloudflare while the small HTML body says `403 Forbidden` and `nginx`. No app bundle or API was reached. The cause is not established, and no attempt was made to bypass the response. Evidence: `.tmp/trafiklive-rea-403-evidence.json`.

**[BELUM TERVERIFIKASI]** This specific headless run did not reach the app; its 403 does not establish an nginx rule. Later headful capture, local headers and bundle inspection close several of its app/API gaps; the remaining gaps are listed at the end of this document. The independent blueprint remains based on authorized data, not copied undocumented target contracts.

## Updated HTTP facts and implementation boundaries

**[TERVERIFIKASI HTTP]** User-reported manual A/B samples show Chrome 131 desktop UA → `200 OK` and `HeadlessChrome/159` → `403 Forbidden` with an nginx error body, behind Cloudflare. The sample changes browser version as well as the headless token, so a `HeadlessChrome` block remains **[HIPOTESIS]**. Do not depend on spoofing a particular UA in an independent product; use documented APIs and legitimate user/browser access.

The reported 200 response CSP restricts scripts/fonts to same-origin, images to same-origin plus `data:`/`blob:`, and connections to same-origin plus `wss://transit.oyenza.com`, `wss://transit.vantis.sh`, and `wss://trafik.live`. This can guide policy-compatible independent deployment choices, but does not establish which origins the target actually contacts. The user-reported permissions policy disables camera/microphone and enables geolocation only for the same origin.

An earlier shell fetch failed DNS before receiving a response. The later supplied local artifacts provide HTTP and bundle evidence documented below. For an independent product, use authorized transit feeds, a licensed MapLibre-compatible style/tiles, documented API contracts, and explicit freshness/fallback semantics; target endpoint paths and CSP allowlists are not substitutes for feed documentation.

## Evidence-based implementation notes (2026-12-18)

This update replaces the earlier claim that no bundle/network capture was available. A single REA `headless:false` run received HTTP 200, loaded the app and map, opened Rute, selected route 1, opened Halte and captured about 20 seconds idle. The capture retained 74 HTTP transactions (all 2xx) and one WebSocket; feed status stayed disconnected with zero buses. Raw evidence is at `.tmp/trafiklive-rea-headful-evidence.json`. The one-shot run was sufficient to establish transport and UI facts, while live bus-position behavior remains unobserved.

**[TERVERIFIKASI DARI BUNDLE]** Target implementation facts that can inform a clean independent design: a versioned static-data loader; a same-origin `/api/live` WebSocket using debounced, rounded viewport frames; compact snapshot/delta bus records; a MapLibre inline style with same-origin vector tiles/glyphs; GeoJSON route/stop layers and a custom WebGL bus layer; and schedule information retained when the feed is down. Keep these as architecture patterns, not copied code, endpoint contracts, source data, branding, or assets.

**[TERVERIFIKASI HTTP]** In the observed app version, `/api/meta` was no-store and disclosed a version plus static JSON paths. Hashed assets used immutable caching. `/api/stats` recurred about every 10 seconds; `/api/news` returned an empty versioned list; `/air/v1/live/traffic` was a separate fixed-bbox aircraft feed, also sampled at 10-second intervals. The bus stream was `/api/live`, not that aircraft `bbox` endpoint. A standalone service should make its own public API and avoid treating third-party undocumented paths as an integration source.

### Recommended independent service contract

Use a documented and licensed feed adapter that exposes stable IDs and explicit timestamps. For example:

```text
GET /api/v1/meta
  -> {datasetVersion, realtime:{connected,lastMessageAt,entityCount}}
GET /api/v1/routes?version=<datasetVersion>
  -> {routes:[{id,shortName,longName,mode,color,headways[]}]}
GET /api/v1/stops?bbox=<validated-bounds>
  -> {stops:[{id,name,lat,lon,routeIds[]}]}
GET /api/v1/routes/{id}/schedule
  -> {directions:[{id,stops:[{stopId,sequence,scheduledOffsetMin}]}]}
GET /api/v1/vehicles?bbox=<validated-bounds>
  -> {observedAt,vehicles:[{id,routeId,tripId,lat,lon,bearing,ageSec}]}
WS /api/v1/live
  client: {type:"view",bbox:[west,south,east,north],zoom:number}
  server: {type:"snapshot"|"delta",observedAt,vehicles:[...],removedIds:[...]}
```

This is a proposal, **not** the target API schema. Validate and cap viewport size, rate-limit per client, version frames, and use a documented heartbeat/timeout contract. Offer polling as a deliberate fallback only if the chosen provider permits it. Keep feed connectivity and entity count as separate states: an empty but healthy feed is not the same as a disconnected feed.

### UI, map and fallback decisions

- Use MapLibre with an independently licensed style and tile provider. Keep glyph, sprite, image and tile origins explicit in CSP and provider terms.
- Render static routes/stops as GeoJSON sources; use a dedicated efficient layer for live points only if the feed volume warrants it. Interpolate only between timestamped observations, and mark stale positions clearly.
- Debounce map movement, quantize view requests, cancel stale requests, and publish freshness separately from the count of vehicles.
- Keep schedule, route geometry and stops usable when realtime disconnects. Make “no vehicles currently reported” distinct from “feed unavailable.”
- Store user preferences locally with documented keys and retention. Keep nearby-stop geolocation opt-in and explain when coordinates leave the device.

### Evidence status and remaining unknowns

**[TERVERIFIKASI REA HEADFUL]** Headful Chrome 159 received 200, opened the map and same-origin `/api/live` socket, route 1 displayed schedule fallback, and Halte tab opened. No location permission was granted. **[TERVERIFIKASI DARI BUNDLE]** View frame shape, reconnect logic, vehicle mapper, static route/stop mapper, MapLibre sources/layers, inline style and localStorage use are documented in `03-client-logic-and-ui.md`.

**[BELUM TERVERIFIKASI]** A nonempty live bus payload, WebSocket handshake response headers, exact `/api/halte/{id}` and `/api/bus/{id}` response schemas, tile-cache behavior, and the exact nginx headless rule remain unavailable. The user’s Chrome 131 200 versus HeadlessChrome 159 403 pair and headful Chrome 159 200 indicate a correlation with headless request characteristics but do not isolate the server predicate. Use authorized feeds and documented contracts for any independent implementation.

## Practical deployment profile: FastAPI/PostGIS/Redis/Next.js on 2 vCPU / 4 GB / 60 GB

This is a proposed independent deployment plan, not a claim about trafik.live internals. Obtain and normalize licensed GTFS/GTFS-RT or another authorized transit feed.

### Data paths and storage

1. **Static transit:** Import routes, stops, shapes, trips, and schedule/headway data into PostgreSQL/PostGIS. Build versioned JSON snapshots from that database. Serve compressed JSON (`br` or gzip) behind Nginx/Caddy with content-hash/version URLs, `ETag`, and `Cache-Control: public, max-age=31536000, immutable`. Keep a small mutable `/api/meta` pointer with `no-cache`/short TTL. Add sample and max-response-size checks before publishing a dataset.
2. **Bus realtime:** One async ingestion task per source normalizes authorized updates and writes the latest positions/feed health to Redis. Publish changed records to a Redis channel. FastAPI WebSocket sessions subscribe through one shared fan-out task per process, not one upstream poll per client. On connection, send a compact current snapshot, then deltas/removals. Clients send quantized `view` bounds; server validates geographic ranges, caps bbox area and update rate, and filters by viewport. Send only changed entities, batch deltas, and use a heartbeat/idle timeout with exponential reconnect. Redis Pub/Sub is lossy, so reconnect always starts with a fresh snapshot; use Redis Streams only if durable replay is a real product requirement.
3. **Aircraft or other secondary layer:** Keep it on a separate endpoint and data model. Ingest a permitted source into a separate Redis key/channel, or use a distinct bounded HTTP endpoint with its own rate and freshness metadata. Do not put aircraft and buses in the same type namespace or make one feed failure take down the other.
4. **Schedule fallback:** Keep static schedule and route geometry loaded independently of realtime. UI state should distinguish `connected + empty`, `connected + stale`, and `disconnected`; on disconnect, switch route timing labels to schedule estimates without removing route/stop geometry.

### Component choices and resource guardrails

- **FastAPI:** use async endpoints and a single Uvicorn worker initially if WebSocket fan-out and ingestion share process memory. Keep source ingestion in a separate process/task so slow clients cannot block feed handling. Add bounded outbound queues per socket; drop/coalesce stale position deltas and force a fresh snapshot rather than allowing unbounded RAM growth.
- **Redis:** allocate a fixed small memory budget (for example 256–512 MB), use TTLs for live state, bounded payloads, and a channel per dataset/region rather than per user. Avoid duplicate feed consumers per API worker. Monitor client count, pub/sub lag, queue drops, Redis memory and reconnect rate.
- **PostgreSQL/PostGIS:** keep static datasets as primary durable state; add spatial indexes on stops and any stored vehicle history. Avoid writing every 1-second position to durable tables unless history is a requirement. For read-heavy static transit, publish snapshots instead of issuing a multi-join query on every map pan.
- **Next.js + TypeScript + MapLibre GL JS:** serve the app as static assets where possible. Keep route/stops GeoJSON separate from live positions. Limit feature count by bbox/zoom, simplify geometry by zoom, and cluster stops. Prefer a licensed external vector tile service for a 4 GB VPS; self-hosting a country-scale tile stack and tile generation is likely to dominate disk, memory and operational load. Keep glyph/sprite/tile response sizes bounded and attribution visible.
- **Fan-out limits:** 2 vCPU cannot sustain unlimited per-socket JSON serialization. Begin with a conservative operational cap (for example, 100–200 concurrent sockets), a max outbound queue of a few messages, and viewport subscriptions; load-test realistic update bursts before raising the cap. This is a starting guardrail, not a measured capacity guarantee. A single shared update at ~1 Hz, only when data changed, is materially cheaper than per-client polling or full snapshots every second.
- **Disk:** reserve the 60 GB volume for OS/container layers, database/indexes, logs, backups and a small rolling artifact cache. Set retention and log rotation. Avoid unbounded vehicle history and locally cached nationwide vector tiles; track database growth and backup size.

### Minimal deployment shape

```mermaid
flowchart LR
  FE[Next.js static client + MapLibre] -->|versioned JSON / meta| EDGE[Nginx or Caddy]
  FE -->|viewport WebSocket| API[FastAPI async API]
  EDGE --> API
  ING[Authorized feed ingestor] -->|latest state + publish| REDIS[(Redis)]
  API <-->|snapshot / pub-sub| REDIS
  ING -->|static imports| PG[(PostgreSQL + PostGIS)]
  API -->|route/stop query, admin only| PG
  FE -->|licensed vector tiles| TILE[External tile provider]
```

Keep PostGIS for durable schedules and geometry, Redis for short-lived live state and fan-out, and static JSON for efficient client delivery. Add metrics for feed age, entity count, p50/p95 API latency, active sockets, outbound queue depth, Postgres/Redis memory, CPU, disk and backup status. A single-VPS design has no high availability; document restart/recovery behavior and take off-host database backups.

### Outstanding target evidence

**[TERVERIFIKASI HTTP]** The four downloaded transit JSON bodies total 2,383,095 decoded bytes: 1,224,987 (`static`), 119,058 (`core`), 365,672 (`patterns`), and 673,378 (`rest`). Store immutable versions and let clients cache by content/version. The decoded batch is only about 2.3 MiB, so it does not change the 2 vCPU / 4 GB / 60 GB sizing recommendation; reserve a few MiB per retained version plus parsed-object/runtime overhead. The downloaded headers use `Transfer-Encoding: chunked`, so their exact gzip transfer sizes are not known; prior REA Brotli `Content-Length` exists for core/rest/patterns only. Do not size from the ETag suffix or assume all four copies are loaded simultaneously.

**[BELUM TERVERIFIKASI]** These file measurements do not include Postgres indexes, Redis live state, tile storage, logs, backups, or traffic under load. The WebSocket fan-out cap remains an initial conservative operating limit that needs load testing; the payload files themselves are not a capacity concern at this VPS size.
