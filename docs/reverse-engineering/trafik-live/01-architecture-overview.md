# Architecture overview

## Scope and evidence conditions

Observed on `https://trafik.live/` on 2026-12-18 (Asia/Jakarta). This is a client-side inspection of the public page. The site itself reported the live feed disconnected and zero buses during the captured sessions, so the live-marker path could not be exercised.

## Stack findings

| Area | Finding | Evidence and confidence |
|---|---|---|
| Document/app shell | Single-page app shell with the title “Bus Jakarta Live · Peta langsung semua bus TransJakarta”; current view state is encoded in a hash such as `#@-6.20029,106.82290,11.3`. | Direct DOM and URL observation. |
| JavaScript delivery | One ESM entry at `/assets/app-LTMX4MGU.js`, with many hashed `/assets/lib-*.js` module-preload chunks. | `document.scripts` and observed `rel=modulepreload` URLs. |
| CSS | `/assets/app-RHEQTVTM.css`. | Observed stylesheet link. |
| Framework | **Unknown.** Hashed ESM chunks alone do not prove React, Vue, Svelte, Vite, or another framework. Bundle source was not available through the inspection tools. | Explicit unknown. |
| Map renderer | MapLibre GL. | DOM contains `#map.map.tm-map.maplibregl-map`, a `canvas.maplibregl-canvas`, and MapLibre control/container classes. This is direct evidence. |
| Map data | A MapLibre font glyph resource is present at `/tiles/fonts/Noto%20Sans%20Medium/0-255.pbf`; another glyph range `8192-8447.pbf` was observed. | Direct resource inventory. These are font PBFs; no basemap tile URL pattern was established. |
| Media/CCTV | No video, HLS, DASH or snapshot stream was observed on the home route. The UI links to `/cctv` and advertises 477 cameras, but that linked page was not inspected. | Root-page inventory only; CCTV stream type remains unknown. |
| Hosting/CDN | **Unknown.** Hashed assets and same-origin APIs were observed, but response headers, DNS/CDN attribution and proxy configuration were unavailable. | Explicit unknown; no Cloudflare/Vercel/Nginx claim. |
| Service worker | Not verified. | Browser page inspection did not expose a reliable service-worker state. |

## Visible route structure

The root page contains three in-app views: **Peta**, **Rute**, and **Halte**. The page also exposes navigation links to `/kereta`, `/cctv`, `/river`, `/ketemu`, and external `iso.trafik.live/`. On the route view, a sample BRT route (“1, Blok M - Kota”) opens a detail panel with direction tabs, stop names, scheduled intervals and a 20-stop list. The stops view offers device location for nearby stops; this interaction was not activated.

## Observed data flow

```mermaid
flowchart LR
  B[Browser] -->|GET-like page resources; exact methods not captured| A[trafik.live app shell and hashed ESM assets]
  A --> M[MapLibre GL canvas]
  A -->|/api/meta| META[Feed state and versioned data paths]
  A -->|/data/* JSON resources| STATIC[Versioned route and schedule data]
  A -->|/air/v1/live/traffic?bbox=...| LIVE[Live traffic endpoint]
  A -->|/api/stats and /api/news| AUX[Auxiliary same-origin resources]
  A -->|/tiles/fonts/*/*.pbf| FONTS[Map glyph PBF resources]
  STATIC --> M
  LIVE -->|No buses; feed disconnected in captured session| A
  M --> UI[Route, stop, schedule and filter panels]
```

All listed runtime resource origins were `trafik.live`. That proves same-origin client requests, not the upstream source behind the server. Whether the origin proxies official feeds or generates the data itself is **[HIPOTESIS]** and cannot be determined from this client-only evidence.

## Live-data state at observation

The page displayed “Posisi bus belum tersedia” / “Belum ada bus melapor.” Opening route 1 showed “Data langsung terputus” and fell back to an approximate scheduled interval (`~6 mnt`) plus the stop sequence. A readable `/api/meta` response contained `feed.ok=false`, `feed.connected=false`, `feed.lastMsgAt=null`, `feed.buses=0`, and `feed.mode="live"`. These observations establish the fallback state for this session, not a permanent service condition.

## REA controlled capture update (2026-12-18)

**[TERVERIFIKASI LIVE]** A separate REA MCP `capture_browser_scenario` run launched headless Chrome 159 and requested `GET https://trafik.live/` once. It received HTTP `403`; the captured 915-byte HTML body contains a `403 Forbidden` heading and the text `nginx`. Response headers identify `server: cloudflare`, `cf-cache-status: DYNAMIC`, `cf-ray: a6bc543fcf37f8ef-SIN`, `content-type: text/html; charset=utf-8`, and `content-encoding: zstd`. The observed response traversed Cloudflare and its body identifies nginx, but the cause of denial is unknown. This is specific to this controlled capture and does not invalidate the separate successful browser observations above.

The response CSP permits same-origin scripts/styles and connections to `wss://transit.oyenza.com`, `wss://transit.vantis.sh`, and `wss://trafik.live`. **[TERVERIFIKASI LIVE]** These are policy allowlist entries only; no connection to those WebSocket origins was observed. The HTML references a Cloudflare Insights beacon, but its request failed under the page CSP (`script-src 'self'`). No app shell, ESM bundle, map style, glyph, API metadata or live-data request was reached in this REA run. Later planned UI steps were canceled because the map canvas never appeared.

```mermaid
flowchart LR
  R[REA headless Chrome 159] -->|GET /| CF[Cloudflare edge]
  CF -->|403 text/html; 915 bytes| N[Error page: 403 Forbidden / nginx]
  N -.->|CSP blocks external beacon| INS[static.cloudflareinsights.com]
  N -.->|App never booted| APP[App bundles, MapLibre, APIs: not reached]
```

**[BELUM TERVERIFIKASI]** CDN cache behavior beyond the observed `DYNAMIC` response, origin configuration, app/CDN asset headers, basemap style/tile pipeline and server-side upstream remain unknown. The REA error response is not evidence that app API endpoints are unavailable.

## A/B User-Agent and CSP update (2026-12-18)

**[TERVERIFIKASI HTTP]** User-reported manual `curl.exe` samples: a desktop UA containing `Chrome/131.0.0.0` received `HTTP/1.1 200 OK` (`CF-RAY: a6bc6577089eff85-SIN`, `Server: cloudflare`, `cf-cache-status: DYNAMIC`, `last-modified: Tue, 15 Dec 2026 06:26:48 GMT`, `etag: W/"6b20dda8-2590"`, `Cache-Control: no-cache, no-transform`). A `HeadlessChrome/159.0.0.0` UA received `HTTP/1.1 403 Forbidden`; the returned HTML says `nginx` (`CF-RAY: a6bc65b28e70fe18-SIN`). Provenance: user-provided command output, not independently reproduced in this session. The differing UA token and browser version are confounded; **[BELUM TERVERIFIKASI]** whether nginx blocks the literal `HeadlessChrome` token, version 159, or another request difference. Treat UA-specific blocking as **[HIPOTESIS]** until isolated by code/config or controlled evidence with other request variables held constant.

The reported `200` response CSP is:

```text
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self' wss://transit.oyenza.com wss://transit.vantis.sh wss://trafik.live; media-src 'self' blob:; worker-src 'self' blob:; child-src blob:; frame-ancestors 'self'; base-uri 'self'; form-action 'self'
```

The reported `permissions-policy` is `geolocation=(self), camera=(), microphone=()`. The user also supplied the root element attributes: `<html lang="id" data-oyen-avatar="/oyen/bus.webp" data-oyen-avatar-set="/oyen/bus.webp 1x, /oyen/bus@2x.webp 2x" data-oyen-wait="/oyen/bus-wait.webp" data-oyen-wait-set="/oyen/bus-wait.webp 1x, /oyen/bus-wait@2x.webp 2x">`.

**[TERVERIFIKASI HTTP]** Policy implications: scripts, fonts, and ordinary images are restricted to the page origin; images additionally permit `data:` and `blob:`. Styles allow inline styles. Connections may use the same origin or the three listed WebSocket origins. This is an allowlist, not proof the app connects to those WebSockets. It is consistent with the earlier captured Cloudflare Insights external script being blocked by `script-src 'self'`; actual runtime use of other resources is not established by CSP alone.

The REA 403 capture remains separate evidence: it recorded `HeadlessChrome/159.0.0.0` with status 403 and `cf-ray: a6bc543fcf37f8ef-SIN`. Cross-session A/B reports support a correlation, not a proven nginx rule or root cause.

## Local artifact and one headful capture update (2026-12-18)

This section supersedes earlier unknowns where later local artifacts provide stronger evidence. Sources: `.tmp/bundles/index.html`, `api_meta.json`, the matching `.tmp/headers/*` files, `assets/app-LTMX4MGU.js`, application libraries listed below, and `.tmp/trafiklive-rea-headful-evidence.json`.

**[TERVERIFIKASI HTTP]** One REA `headless:false` scenario used Chrome 159 with a regular UA (`Chrome/159.0.0.0`, no `HeadlessChrome` token) and received `200` for `/`. Captured root response: Cloudflare, `cf-cache-status: DYNAMIC`, `CF-RAY: a6bc8657fb39984f-SIN`, `text/html`, gzip, `Cache-Control: no-cache, no-transform`, ETag `"6b20dda8-2590"`, Last-Modified `Tue, 15 Dec 2026 06:26:48 GMT`. The response was 24,804 decompressed bytes. The user’s Chrome 131 200 and headless Chrome 159 403 remain confounded by version and request differences; the headful Chrome 159 success makes “version 159 alone is blocked” less likely, but does not prove a specific `HeadlessChrome` rule.

**[TERVERIFIKASI HTTP]** HTML and hashed JS/CSS artifacts were served through Cloudflare. The entry `/assets/app-LTMX4MGU.js` is an ESM bundle; HTML preloads local hashed chunks. HTML is dynamic/no-cache; hashed assets have `public, max-age=31536000, immutable` and observed Cloudflare HIT. `/api/meta` is JSON with `no-store`. The app builds its MapLibre style inline in `lib-2YWNMEIE.js` (`Y`); it does not fetch a separate style JSON in this capture. Its vector tile template is same-origin `/tiles/idn-base-v1/{z}/{x}/{y}.mvt`, and glyph template is `/tiles/fonts/{fontstack}/{range}.pbf`. A generated sprite URL was not found; image assets are added in code. These observations align with CSP `'self'` restrictions for scripts/fonts/images.

**[TERVERIFIKASI DARI BUNDLE]** App data flow is: static metadata and versioned route data via `lib-VU45A2DT.js`; MapLibre basemap from same-origin tiles/glyphs and app-owned route/stop GeoJSON layers via `lib-TNPY5AS2.js`; live bus state from same-origin `wss://trafik.live/api/live` via `app-LTMX4MGU.js`. The CSP-listed `transit.oyenza.com` and `transit.vantis.sh` were not selected or connected in the observed code path. One separate fixed-bbox `/air/v1/live/traffic` polling path is aircraft data, not bus data.

```mermaid
flowchart LR
  B[Chrome browser] -->|GET /, hashed ESM/CSS| CF[Cloudflare edge]
  CF -->|HTML dynamic; hashed assets immutable| B
  B -->|GET /api/meta| META[Version + feed state]
  META -->|versioned JSON paths| DATA[static/core/rest/patterns]
  B -->|WSS /api/live, view bbox + zoom| WS[Same-origin bus feed]
  WS -->|hello/snap/delta/feed frames| STATE[Client bus state]
  B -->|GET /api/stats, /api/news| AUX[Auxiliary APIs]
  B -->|GET /tiles/idn-base-v1/*.mvt and fonts/*.pbf| TILE[Same-origin MapLibre tiles]
  DATA --> UI[Route/stop GeoJSON + schedule UI]
  STATE --> MAP[MapLibre custom bus layer]
  TILE --> MAP
  B -->|fixed bbox, ~10s| AIR[/air/v1/live/traffic aircraft API]
```

**[TERVERIFIKASI REA HEADFUL]** The one headful scenario completed map load, route tab, selection of route 1 (“Blok M - Kota”), Halte tab and about 20 seconds idle. Root and all captured HTTP transactions returned 2xx (74 transactions); the `/api/live` WebSocket opened. The feed remained `ok:false, connected:false, buses:0`; route detail displayed the schedule fallback. This is a time-bound observation, not service-health proof.

**[TERVERIFIKASI DARI BUNDLE]** The compressed static route JSON bodies were not retained in the REA browser event itself, but the later local files were decoded and their schema/joins verified. No live bus position occurred, so vehicle movement/rendering remains code-verified rather than observed with an active bus. No independent upstream provider was identified. REA event data does not include JavaScript initiator stacks; UI/request attribution below is based on the controlled scenario sequence plus bundle call sites.

## Additional local artifact verification (2026-12-18)

**[TERVERIFIKASI HTTP]** The 11 requested chunks and 4 version-matched JSON files now exist with matching raw header files. All report HTTP 200, gzip, chunked transfer, Cloudflare, and immutable one-year cache policy; body inspection found no HTML/403 error. The four JSON files total 2,383,095 decoded bytes. Header files do not include transfer byte counts because responses are chunked. Detailed per-file sizes, ETags, and schemas are in `02-api-and-streams.md`.

**[TERVERIFIKASI DARI BUNDLE]** The static data splits into route/shape core, packed stops and trip-to-shape rest, and stop-time patterns; a merged static JSON is also provided. Their shared version and referential joins were checked. The extra chunks contain search, news voting, CCTV, aircraft, underground-map, seasonal UI and HLS player code. The two alternate CSP WebSocket origins do not occur as literals in these 11 chunks; this negative code search is now complete for the batch, while the CSP itself remains only an allowlist.

**[BELUM TERVERIFIKASI]** Seven further imported JS modules and several referenced assets remain absent; see `02-api-and-streams.md`. Live bus messages with `buses > 0`, WebSocket handshake headers, target-side nginx rule, and actual server-side aircraft upstream remain unobserved.
