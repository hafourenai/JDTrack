# API and stream catalog

## Capture limits

The first passive resource inventory lacked methods, statuses and bodies. Later REA headful capture plus the user's locally supplied header/body files supersede those limits for the rows marked verified below. A direct shell HTTP attempt earlier failed at DNS resolution and is not a target-side error. The 15-file offline verification did not use the network.

No authorization token or signed URL appeared in the observed request URLs. REA captured ordinary same-origin browser request headers for the headful run, but not JavaScript initiator stacks. No bus positions were active, so the live vehicle object shape remains code-derived rather than confirmed by a nonempty runtime frame.

## Observed endpoints and resources

| Method/status | URL or pattern | Observed source | Response / role evidence |
|---|---|---|---|
| `GET 200` | `https://trafik.live/api/meta` | App loader `V()` | JSON 320 bytes, `no-store`; version pointers and feed state. Saved body `.tmp/bundles/api_meta.json`. |
| `GET 200` | `https://trafik.live/api/stats` | `fetch` resource | Response keys `{now,buses,byKind,byRoute}`; sample was zero buses. Recurred about every 10 seconds in REA headful capture. |
| `GET 200` | `https://trafik.live/api/news` | `fetch` resource | JSON `{"v":1,"items":[]}`, 18 bytes, `no-store`. |
| `GET 200` | `https://trafik.live/data/core-20261120-6f0c4f91-b4.json` | `/api/meta` pointer | Raw body available locally; core route and base shape model. Encoded HTTP header observations are listed below. |
| `GET 200` | `https://trafik.live/data/rest-20261120-6f0c4f91-b4.json` | `/api/meta` pointer | Raw body available locally; packed stops, rest shapes and trip-to-shape links. |
| `GET 200` | `https://trafik.live/data/patterns-20261120-6f0c4f91-b4.json` | `/api/meta` pointer | Raw body available locally; trip stop sequences, time offsets and frequency tuples. |
| `GET 200` | `https://trafik.live/data/static-20261120-6f0c4f91-b4.json` | `/api/meta` pointer | Raw body available locally; merged route/stop/shape/trip object. Whether the page fetches this merged form on the captured path is not established. |
| `GET 200` x3 | `https://trafik.live/air/v1/live/traffic?bbox=106,-7,107.7,-5.5` | aircraft layer | JSON schema `{gen,serverTime,bbox,aircraft,uncovered}`; about 10-second cadence. This is aircraft data, not bus positions. |
| Likely GET; status/body unavailable | `https://trafik.live/assets/asset-krl-7Y4QYY2D.json` | `fetch` resource | JSON-named rail data asset; exact payload unavailable. UI separately labels rail schedules “Menurut jadwal.” |
| Likely GET; status/body unavailable | `https://trafik.live/data/jakarta-CGK.json`, `https://trafik.live/data/jakarta-HLP.json` | `fetch` resources | Airport-named JSON resources; payload role/schema not inspected. |
| Likely GET; status/body unavailable | `https://trafik.live/bbm-data/shell.json` | `fetch` resource | Observed resource; meaning unknown. |
| Likely GET; status/body unavailable | `https://trafik.live/_e` | `fetch` resource | Observed resource; purpose and payload unknown. Do not infer telemetry semantics from the short path. |
| Likely GET; status/body unavailable | `https://trafik.live/_d/batch?client_id=<uuid>` | `fetch` resource | Observed with a client ID query parameter; exact purpose/owner is not established. |
| Likely GET; status/body unavailable | `https://trafik.live/_d/track?website_id=<uuid>` | `fetch` resource | Observed with a website ID query parameter; exact purpose/owner is not established. |
| Likely GET; status/body unavailable | `https://trafik.live/_d/vitals?client_id=<uuid>` | `fetch` resource | Observed with a client ID query parameter; payload unknown. |
| Likely GET; body/status unavailable | `https://trafik.live/tiles/fonts/Noto%20Sans%20Medium/{range}.pbf` | preload/fetch resources | MapLibre glyph/font PBFs observed for ranges `0-255` and `8192-8447`; not evidence of vector map tile payloads. |

The route 1 detail UI exposes a 20-stop sequence, directions, approximate service interval and minute offsets from the route origin. The locally decoded data schema and join paths are documented in “Static transit JSON schema and joins” below; individual JSON examples there are short samples, not full dataset dumps.

## Streaming and media

- **Live bus feed:** `[TERVERIFIKASI REA HEADFUL]` the page opens `wss://trafik.live/api/live`; feed stayed disconnected with zero buses. `view`, `hello`, `feed`, `snap` and `delta` message structures and timing are described below.
- **Aircraft feed:** `/air/v1/live/traffic?bbox=106,-7,107.7,-5.5` returned JSON three times at about 10-second intervals. It is not a bus endpoint.
- **CCTV:** `[TERVERIFIKASI DARI BUNDLE]` the added chunks show CCTV metadata/sightings APIs and a MapLibre camera layer. HLS.js is present as a vendor module, but no actual playlist/stream URL or live CCTV response was captured.
- **Tiles:** MapLibre vector tiles at `/tiles/idn-base-v1/{z}/{x}/{y}.mvt` and glyph ranges were captured with HTTP 200; see the API table above and architecture document.

## Provenance and upstream

All observed API and data URLs are same-origin (`trafik.live`). No direct third-party upstream API URL was visible in the captured resource inventory. It is **[HIPOTESIS]** that the server supplies, transforms or proxies upstream transit data; the client evidence does not identify the original feed provider.

## REA MCP network capture update (2026-12-18)

**[TERVERIFIKASI LIVE]** REA controlled capture evidence is saved at `.tmp/trafiklive-rea-403-evidence.json` (106,692 bytes; 9 records). It records the initial document request and a failed external beacon; no app API or stream request was reached because the document returned 403. The capture is headless Chrome 159 and is distinct from the successful browser inspection summarized above.

| Method | URL | Status | Request details | Response details | Initiator / schema |
|---|---|---:|---|---|---|
| `GET` | `https://trafik.live/` | `403` | No query. Captured `Accept-Language: id-ID`, `Sec-Fetch-Dest: document`, `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Site: none`, `User-Agent: ... HeadlessChrome/159.0.0.0 ...`. No auth/token header observed. | 915-byte body (`text/html; charset=utf-8`, encoded `zstd`), SHA-256 `1e10c5a02283fd17c5e1d1c86d38fa8603a071743fd4cef8907cb1f8ab4a4287`. Headers: `server: cloudflare`; `cf-cache-status: DYNAMIC`; `cf-ray: a6bc543fcf37f8ef-SIN`; `server-timing: cfCacheStatus;desc="DYNAMIC"` and `cfEdge;dur=22,cfOrigin;dur=46`; `vary: Accept-Encoding`; CSP, NEL, `x-content-type-options: nosniff`, `x-frame-options: SAMEORIGIN`. Body excerpt: `<title>403 Forbidden</title>`, `<h1>403 Forbidden</h1>`, `nginx`. | Browser navigation, no JS initiator. Error HTML, not app JSON. |
| `GET` attempted | `https://static.cloudflareinsights.com/beacon.min.js/vce701823e78c4301a35b7e07294d87301792088814092` | Failed (CSP) | Error-page HTML reference; request has `Origin: https://trafik.live` and `Referer: https://trafik.live/`. | No response/status/body captured. CSP is `script-src 'self'`; console records CSP block. | Error-page script reference; not app bundle. |

REA events record request/response data but **do not capture JavaScript initiator stacks**. Event receipt order is not proof of causal UI-to-request mapping. The response body is retained as Playwright response bytes; REA warns these may not always equal original wire bytes if it obtains a body through a follow-up. No JSON schema, API status, WebSocket handshake/frame, SSE event, tile, or media stream was obtained.

**[TERVERIFIKASI DARI BUNDLE]** None in this REA pass: the application bundle did not load, so earlier bundle-related gaps remain open. **[BELUM TERVERIFIKASI]** Exact status/headers/payload for previously observed `/api/meta`, `/api/stats`, `/api/news`, `/data/*`, `/air/v1/live/traffic` and glyph requests; initiator symbols; and existence/use of realtime endpoints. The earlier `/api/meta` JSON excerpt remains a separate observation with no reported HTTP status.

## User-reported HTTP A/B and CSP evidence (2026-12-18)

**[TERVERIFIKASI HTTP]** The following is transcribed from the user's manual `curl.exe` output; it was not independently reproduced here. The local curl attempt in this session failed before receiving a response because the workspace resolver could not resolve `trafik.live` (curl exit 6). Do not interpret the local DNS failure as a target-side response.

| Request UA | Status / CF Ray | Reported response headers and body |
|---|---|---|
| Desktop Chrome `131.0.0.0` | `200 OK`; `a6bc6577089eff85-SIN` | `Server: cloudflare`; `cf-cache-status: DYNAMIC`; `last-modified: Tue, 15 Dec 2026 06:26:48 GMT`; `etag: W/"6b20dda8-2590"`; `Cache-Control: no-cache, no-transform`. |
| `HeadlessChrome/159.0.0.0` | `403 Forbidden`; `a6bc65b28e70fe18-SIN` | HTML error body contains `nginx`. |

This is an A/B association, not proof of a UA-token rule: the browser versions also differ (`131` vs `159`) and other request details may differ. **[HIPOTESIS]** nginx/origin policy may reject headless automation; **[BELUM TERVERIFIKASI]** the specific rejection predicate. Earlier REA observation independently recorded `403`, `cf-ray: a6bc543fcf37f8ef-SIN`, `server: cloudflare`, and a body containing `nginx`, with `HeadlessChrome/159.0.0.0`.

The user-reported `200` response policies:

```text
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self' wss://transit.oyenza.com wss://transit.vantis.sh wss://trafik.live; media-src 'self' blob:; worker-src 'self' blob:; child-src blob:; frame-ancestors 'self'; base-uri 'self'; form-action 'self'
Permissions-Policy: geolocation=(self), camera=(), microphone=()
```

`'self'` on `script-src`, `font-src` and the `img-src` source list restricts those resources to the site origin (with `data:`/`blob:` exceptions for images). `connect-src` explicitly allows the three WebSocket origins in addition to same-origin; this does not prove any handshake or message format. The same CSP explains the earlier captured Cloudflare Insights beacon rejection. Root HTML attributes supplied with the 200 response:

```html
<html lang="id" data-oyen-avatar="/oyen/bus.webp" data-oyen-avatar-set="/oyen/bus.webp 1x, /oyen/bus@2x.webp 2x" data-oyen-wait="/oyen/bus-wait.webp" data-oyen-wait-set="/oyen/bus-wait.webp 1x, /oyen/bus-wait@2x.webp 2x">
```

## Lightweight acquisition outcome

**[TERVERIFIKASI HTTP]** One local request was attempted using a desktop Chrome 131 UA; `curl.exe` returned exit 6, `Could not resolve host: trafik.live`. No HTML or bundle bytes were acquired through the local shell. See `.tmp/static-acquisition-status.md`; `.tmp/bundles/` is present but contains no captured bundles. A web reading surface separately rendered the app's homepage and `/api/meta`; it reports the same static version pointer and feed state (`connected:false`, `buses:0`) but does not expose raw status/header collections or downloadable bundle bytes. Therefore this is not a substitute for the user-reported HTTP headers or for an artifact capture.

**[BELUM TERVERIFIKASI]** Status/headers/payloads for the data JSON, MapLibre style, live bbox endpoint, and app chunks remain unknown from this session. Keep the earlier `/api/meta` body as its prior observation; current web reading did not report its HTTP status or caching headers.

## Offline artifacts and headful REA capture (2026-12-18)

The following entries supersede earlier “status unavailable” notes when they overlap. Artifact source: `.tmp/trafiklive-rea-headful-evidence.json` (92,659,056 bytes, 26 retained records) and `.tmp/bundles/` plus `.tmp/headers/`. Root request succeeded once in REA `headless:false`; there were 74 HTTP transactions, all 2xx, and one WebSocket connection. REA did not retain bodies for some large compressed JSON resources and does not provide JS initiator stacks. “Initiator” below is therefore a bundle call-site or scenario attribution, not a captured stack.

| Method / status | URL | Response headers and size | Verified response shape / role | Initiator evidence |
|---|---|---|---|---|
| `GET 200` | `/` | `text/html; charset=utf-8`; gzip; 9,616 compressed bytes; 24,804 bytes after browser decompression; `Cache-Control: no-cache, no-transform`; ETag `"6b20dda8-2590"`; Cloudflare DYNAMIC; `CF-RAY a6bc8657fb39984f-SIN` | HTML shell, Indonesian root attributes, app entry + CSS + modulepreloads | Browser navigation; `.tmp/headers/index.html` and REA evidence |
| `GET 200` | `/api/meta` | JSON UTF-8; `no-store`; 320 bytes | `{static,staticUrl,patternsUrl,coreUrl,restUrl,feed}`; feed `ok:false`, `connected:false`, `lastMsgAt:null`, `buses:0`, `mode:"live"` | `V()` in `lib-VU45A2DT.js`; saved body `.tmp/bundles/api_meta.json` |
| `GET 200` | `/api/stats` | JSON; 3 calls around `07:41:21.338`, `07:41:31.796`, `07:41:41.852` | keys `{now,buses,byKind,byRoute}`; sample `buses:0, byKind:{}, byRoute:{}` | `tr()` in `app-LTMX4MGU.js`; 10-second interval |
| `GET 200` | `/api/news` | JSON, 18 bytes, `no-store` | `{"v":1,"items":[]}` | app bundle fetch site |
| `GET 200` | `/data/core-20261120-6f0c4f91-b4.json` | JSON; Brotli; 28,520 compressed bytes; immutable cache; ETag `"6b00474a-6f68"` | Body not retained; static route dataset part | URL from `/api/meta`; loader in `lib-VU45A2DT.js` |
| `GET 200` | `/data/rest-20261120-6f0c4f91-b4.json` | JSON; Brotli; 198,479 bytes; immutable cache; ETag `"6b00474b-3074f"` | Body not retained; packed stop/trip/shape data expected by bundle | Same loader |
| `GET 200` | `/data/patterns-20261120-6f0c4f91-b4.json` | JSON; Brotli; 41,998 bytes; immutable cache; ETag `"6b00474a-a40e"` | Body not retained; versioned pattern dataset | Same loader |
| `GET 200` | `/assets/asset-krl-7Y4QYY2D.json` | JSON; gzip; 52,286 bytes; ETag `"6b20dd8d-cc3e"` | Body not retained | App module call site; rail asset |
| `GET 200` x3 | `/air/v1/live/traffic?bbox=106,-7,107.7,-5.5` | JSON UTF-8; gzip; `no-store`; Cloudflare DYNAMIC; rate limit `600`, remaining `599`, reset `60`; 3,553 decoded bytes | keys `{gen,serverTime,bbox,aircraft,uncovered}`. Aircraft sample fields: `id,source,callsign,registration,typeCode,category,lat,lon,altitudeFt,onGround,groundSpeedKt,trackDeg,observedAt,positionAgeSec,stale,quality,family,airlineIcao` | Aircraft module; constant Jakarta bbox, ~10-second cadence. This is airplane traffic, not bus vehicles. |
| `GET 200` | `/tiles/idn-base-v1/{z}/{x}/{y}.mvt` | `application/x-protobuf`; gzip; sampled response 48,090 compressed / 62,304 browser bytes; ETag `"7b3b61b46fa8471d"` | MapLibre vector tile; z11/z12 observed | `Y()` style builder in `lib-2YWNMEIE.js` |
| `GET 200` | `/tiles/fonts/Noto%20Sans%20Medium/{range}.pbf` | PBF glyphs; ranges `0-255`, `8192-8447` observed | Font glyph range resources | Inline MapLibre style glyph template |
| `GET 200` | hashed `/assets/app-*.js`, `/assets/lib-*.js`, CSS | `public, max-age=31536000, immutable`; Cloudflare HIT; content encoding varies (captured `.tmp/headers/*`) | Hashed ESM and stylesheet | HTML script/modulepreload; dynamic chunk imports |

**[TERVERIFIKASI REA HEADFUL] WebSocket.** `wss://trafik.live/api/live` opened once. The capture has no HTTP handshake status/header record. Four client frames and 30 server frames were captured. Client sample: `{"t":"view","b":[106.70745,-6.31229,106.95285,-6.0905],"z":11.3}`. Server samples: `hello` with version/static/feed state, `snap` with empty `info`/`pos`, `delta` with empty `info`/`pos`/`rm`, and recurring `feed`. Snapshot/delta cadence was roughly one second, feed status roughly five seconds. No explicit ping/pong heartbeat was observed. The CSP-listed alternate WebSocket hosts did not appear in this session.

**[TERVERIFIKASI DARI BUNDLE]** The `/api/live` client endpoint is generated as `wss://<location.host>/api/live` in `C()` in `app-LTMX4MGU.js`; it is same-origin and distinct from the three CSP allowlist entries in the user's 200 header. See `03-client-logic-and-ui.md` for frame parser, retries, and view quantization.

## Downloaded 15-file batch: HTTP and body verification

**[TERVERIFIKASI HTTP]** All 11 requested JS chunks and four version-matched JSON files have header files and readable bodies in `.tmp`. Each header reports `HTTP/1.1 200 OK`, `Content-Encoding: gzip`, `Transfer-Encoding: chunked`, `Server: cloudflare`; no `Content-Length` is present. Cache policy is `public, max-age=31536000, immutable`. The JS content types are `application/javascript; charset=utf-8`; the data types are `application/json`. Body inspection found no HTML, `403 Forbidden`, or nginx error page; all four JSON documents parsed successfully.

The PowerShell acquisition used `curl.exe --compressed`, so on-disk file sizes below are decoded bytes. Since transfer is chunked and no wire byte counter was saved, exact gzip transfer bytes cannot be recovered from these header files. ETag suffixes are recorded as validators, not treated as transfer-size measurements. CF cache status was HIT/MISS for chunks and DYNAMIC for the four data files.

| File | Decoded bytes on disk | ETag | CF cache |
|---|---:|---|---|
| `lib-3D66IPTY.js` | 3,516 | `W/"6b1ecf23-657"` | HIT |
| `lib-E4YH4VVH.js` | 366,984 | `W/"6b1d72d0-1823e"` | HIT |
| `lib-HVB4MS46.js` | 11,439 | `W/"6b20dd94-125c"` | MISS |
| `lib-IJUDIW6K.js` | 7,151 | `W/"6b1ecf26-afd"` | HIT |
| `lib-K4FTM2NM.js` | 16,493 | `W/"6b20dd94-1933"` | MISS |
| `lib-KIWIKD7Y.js` | 10,439 | `W/"6b20dd94-9f1"` | MISS |
| `lib-LJUB57QO.js` | 141 | `W/"6b20dd88-8d"` | MISS |
| `lib-PT3NR5CW.js` | 95,337 | `W/"6b20dd94-48b9"` | HIT |
| `lib-RMV4SLAM.js` | 180,721 | `W/"6b20dd97-f258"` | HIT |
| `lib-SFSMGFV5.js` | 13,297 | `W/"6b20dd97-13d8"` | MISS |
| `lib-YTOMSGRT.js` | 255 | `W/"6b20dd88-ff"` | HIT |
| `static-20261120-6f0c4f91-b4.json` | 1,224,987 | `W/"6b00474a-3b4b0"` | DYNAMIC |
| `patterns-20261120-6f0c4f91-b4.json` | 365,672 | `W/"6b00474a-a40e"` | DYNAMIC |
| `core-20261120-6f0c4f91-b4.json` | 119,058 | `W/"6b00474a-6f68"` | DYNAMIC |
| `rest-20261120-6f0c4f91-b4.json` | 673,378 | `W/"6b00474b-3074f"` | DYNAMIC |

The earlier headful REA capture saw Brotli representations and recorded `Content-Length` 28,520 (`core`), 198,479 (`rest`) and 41,998 (`patterns`). Those are encoded transfer sizes from that different negotiation/capture; the current curl headers are gzip + chunked. The total decoded size of the four JSON bodies is 2,383,095 bytes; the 11 JS bodies total 705,773 bytes.

## Static transit JSON schema and joins

**[TERVERIFIKASI DARI BUNDLE]** All four files have version `20261120-6f0c4f91-b4`. Validation counts: 241 routes; 694 core shapes plus 532 rest shapes; 7,546 stops; 694 pattern keys and 694 trip-to-shape mappings. All pattern stop IDs resolve to the stop table; all trip mapping shape IDs resolve in the core+rest shape sets; all packed stop route indices resolve to the 241-entry core route array; all four version strings match.

| File | Root fields and shapes | Compact example |
|---|---|---|
| `core-...json` | `{v,gtfs,routes[],shapes[]}`. `gtfs:{url,lastModified,fetchedAt}`. Route fields `{id,short,long,kind,color,text,sort,headway,days?}`. Shape fields `{id,route,dir,p}` where `p` is encoded polyline data. | Route `{"id":"1","short":"1","long":"Blok M - Kota","kind":"brt","color":"#D62126","headway":[[0,1440,6]]}`; shape `{"id":"1-P23_shp","route":"1","dir":0,"p":"zkbe@avzjS…"}`. |
| `rest-...json` | `{v,shapes[],halte,trips}`. `halte` is columnar: `id[]`, `name[]`, cumulative delta `lat[]/lng[]`, route-index lists `r[][]`, and BRT row-index list `brt[]`. `trips` maps pattern/trip key to shape ID. | Packed row 0 `{id:"B00001P",name:"18 Office Park",latDelta:-629915,lngDelta:10683210,r:[174]}`; `trips["1-P23"]="1-P23_shp"`. |
| `patterns-...json` | `{v,trips:{patternId:{s[],t[],f[]}}}`. `s` is ordered stop IDs; `t` is a parallel stop-time offset array (used with ETA-minute values); `f` contains service-frequency tuples. | `"1-P23":{"s":["H00014P","H00265P","H00127P",…],"t":[0,4,6,11,…],"f":[[0,1440,25]]}`. |
| `static-...json` | Merged/expanded view `{v,gtfs,routes[],shapes[],halte[],trips}`. Stop fields `{id,name,lat,lng,r[],brt}`; trip mapping matches `rest.trips`. It has 694 shapes (=162 core+532 rest). | Stop `{"id":"B00001P","name":"18 Office Park","lat":-6.29915,"lng":106.8321,"r":["JAK.46"],"brt":false}`. |

**[TERVERIFIKASI DARI BUNDLE]** In `lib-VU45A2DT.js`, `E()` cumulatively sums packed `rest.halte.lat/lng` and divides by `1e5`; `r` values index `core.routes`, while `brt` is a set of stop-row indexes. `patterns.trips` keys match `rest.trips`; each `rest.trips` value selects a shape by ID. Pattern `s` stop IDs join to `static.halte[].id`. `static` is the merged object shape; the loader also composes core/rest parts and checks their `v` values before use.

**[TERVERIFIKASI DARI BUNDLE]** Route `headway` tuples drive the shown schedule interval; `days` is present as service-day metadata. Stop and pattern tables provide the sequence and relative time offsets. In `app-LTMX4MGU.js`, `ka()` finds the next service interval minute and `je()` maps it to schedule time; `lr()` combines live `next[].etaMin` with pattern `s/t` when available, and can retain static route stop rows when no live times exist. This supports route/schedule UI with a disconnected bus feed without inventing current vehicle positions.

## Additional app chunks and remaining imports

The 11-chunk source scan found no literal `wss://transit.oyenza.com`, `wss://transit.vantis.sh`, `new WebSocket`, `indexedDB`, service-worker, or Worker reference. `localStorage` use occurs in `lib-HVB4MS46.js` (`bjl.news.v.<id>` vote preference) and `lib-SFSMGFV5.js` (`bjl.hw`, `bjl.hw.candy` seasonal overlay). No IndexedDB or app-level ETag implementation was found in this batch.

Bundle-only extra APIs/features: `lib-HVB4MS46.js` POSTs `/api/news/vote` with `{id,v}` and `credentials:"omit"`; `lib-K4FTM2NM.js` reads `/api/cctv/anchors.json`, `/api/cctv/spots.json`, `/api/cctv/sightings.json` and thumbnail paths; `lib-KIWIKD7Y.js` reads `/api/cctv/anchors-lite.json`; `lib-PT3NR5CW.js` reads `/flights/{airport}.geojson`. These were not live-request/status verified in this capture. The detailed layer and polling behavior is in `03-client-logic-and-ui.md`.

**[BELUM TERVERIFIKASI]** Further imports/assets referenced from this batch but absent locally: `lib-7AE75YNA.js`, `lib-NFYLHQB6.js`, `lib-DJT5KVXD.js`, `lib-PTE3TTY4.js`, `lib-GFCG2OQX.js`, `lib-5TJD3G3H.js`, `lib-M5RUQ5ZU.js`, `asset-underground-v1-UHUBQPD7.json`, and three Halloween images. Also unobserved: WebSocket handshake status/headers, actual nonempty bus frame, route/stop API live response payloads, and exact nginx headless predicate. `/data/static-latest.json` and `/catalog/static-latest.json` remain code-level fallback URLs, not captured requests.
