# Client logic and UI behavior

## Evidence inspected

- Page shell title and metadata, script/modulepreload links, route tabs, layer/filter controls and page links.
- Map DOM classes and canvas.
- One route selection (route 1) and the stops tab.
- Browser console logs at the inspected point (no error or warning entries returned).
- Passive resource inventory and public `/api/meta` body.

The REA CLI and its script-source capture were not available, and the current browser interface did not expose bundle text or network response bodies for most assets. The client implementation details below are therefore limited to observable behavior and URLs; no internal state library or transformation function is claimed.

## Rendering and state

The home route is an ESM application with hashed JS and CSS assets. MapLibre GL renders a canvas in `#map`; the visible sidebar has Peta, Rute and Halte tabs. The URL hash at the default view encodes center/zoom-like values (`#@-6.20029,106.82290,11.3`). This supports the inference that view state is shareable in the URL, but persistence/update behavior during pan or zoom was not verified.

The map has controls for 3D view, underground view, map layers, current location and zoom. The bus view has category chips such as BRT, Non-BRT, Mikrotrans, Transjabodetabek, Royaltrans, Rusun and Wisata. The UI controls were observed; their internal filter predicates and fetch consequences were not.

## Route and stop details

Selecting `Rute 1, Blok M - Kota` opens a detail panel with route class/corridor, a direction selector, a schedule interval, a stop list and minute offsets from the route start. The panel says that live data is disconnected and uses a schedule interval fallback. In one session the route showed a 20-stop sequence and `~6 mnt` service interval. The home view showed 221 routes “menurut jadwal”; route view separately divided routes into BRT and integrated transit groups. These counts are display snapshots, not stable backend contracts.

The Halte tab says nearby-stop results need device location. Its “Pakai lokasiku” action was not used because location is unnecessary for the requested analysis. No marker was available to test a bus-marker preview or arrival details; no live buses were reported by `/api/meta`.

## Data loading and fallback behavior

Direct evidence:

- `/api/meta` advertises a static dataset version and paths for `static`, `patterns`, `core` and `rest` JSON assets.
- The same metadata body has `feed.connected=false`, `lastMsgAt=null` and `buses=0` in the captured state.
- A same-origin URL under `/air/v1/live/traffic` includes a `bbox` query.
- Route detail UI reports “Data langsung terputus” and displays scheduled headway and stops.

This supports a fallback from unavailable live positions to static/schedule route information. **[HIPOTESIS]** The bbox parameter is likely used to limit live-data work to the visible map area, but no second viewport capture or response body was available to prove the server's filtering behavior.

Polling cadence, cache TTL, request debounce, retry/backoff, error branches beyond the displayed fallback, and data-to-layer transformation are unknown. The resource inventory showed calls to `/api/stats`, `/api/news` and analytics-looking paths, but it does not provide reliable timing or payloads; it cannot establish a polling interval.

## Consent and technical boundaries

The page displayed an “Izin data pemakaian” prompt explaining that accepting would store a random browser ID and record searches and approximate area when the location action is used. Neither consent choice was made. The prompt is direct UI evidence of the stated behavior, not proof of all telemetry collected. No credentials or signed tokens were visible in observed resource URLs. CORS policy, rate limiting, expiring URL handling and bot defenses remain unverified.

## REA scenario attempt and evidence status (2026-12-18)

**[TERVERIFIKASI LIVE]** The REA scenario attempted page load, followed by planned map zoom/pan, Rute selection, Halte selection, and 25 seconds of idle capture. Root navigation returned 403; the MapLibre canvas selector timed out; subsequent UI actions were canceled. This run produced no UI-to-network mappings and cannot verify route/stop endpoints, viewport requests, polling cadence, WebSocket/SSE frames or media traffic. Do not treat the empty capture as proof that the application has no such behavior.

The captured response shows Cloudflare edge headers (`server: cloudflare`, `cf-cache-status: DYNAMIC`) and an HTML body saying `403 Forbidden` / `nginx`. The Cloudflare Insights script request failed under the error page CSP. The capture has no app JS modules or initiator stack traces. REA documents that event receipt order alone cannot prove action causality.

**[TERVERIFIKASI DARI BUNDLE]** No new bundle symbols or functions were available in this run. Existing first-pass findings remain: a hashed app entry was observed previously, and `/api/meta` then reported zero buses and a disconnected feed. **[BELUM TERVERIFIKASI]** Client parser/mapper fields for vehicle objects, polling/WS/SSE interval and retries, bbox calculation/debounce/rounding/padding, exact fallback condition, MapLibre source/layer type, position interpolation, style/tile URLs and localStorage/IndexedDB/service-worker/in-memory cache behavior. Earlier UI showed schedule fallback while feed was disconnected, but no code path has established the precise condition or branch.

## HTTP policy and static acquisition findings

**[TERVERIFIKASI HTTP]** The user-reported manual A/B request obtained 200 with a desktop `Chrome/131.0.0.0` UA and 403 with `HeadlessChrome/159.0.0.0`. Because both token and browser version changed, the specific bot rule remains **[HIPOTESIS]**. The earlier REA run independently captured the headless UA, Cloudflare 403 response, and nginx text. Do not present a `HeadlessChrome` substring rule as verified.

The user-reported 200 CSP allows `connect-src` to same-origin and `wss://transit.oyenza.com`, `wss://transit.vantis.sh`, and `wss://trafik.live`. It limits `script-src` and `font-src` to `'self'`; `img-src` is `'self' data: blob:`. Thus it constrains where the client may load scripts, fonts and images and permits connections to those WS origins, but does not prove that those connections are opened. The reported permissions policy enables geolocation for self and disables camera and microphone. The root HTML supplies the Oyen avatar/wait asset paths in `data-*` attributes. All these 200-response details are user-provided, not bundle-derived.

**[TERVERIFIKASI HTTP]** Local static retrieval did not progress beyond DNS resolution: one `curl.exe` request using Chrome 131 UA returned exit 6 (`Could not resolve host`). The web reading surface did render the page and read `/api/meta`, but it does not expose raw response headers or downloadable source bundles. No app JS bundle was inspected in this pass. In the installed REA launcher implementation, `browser.headless` is passed to `launchPersistentContext` (`.tools/rea-agents/node_modules/rea-agents/dist/cli-runtime/composition__browserScenario-C2RqUt8m.js`, around line 1900), so a non-headless launch mode exists. The launch option block does not pass a `userAgent` override; no explicit UA override is exposed by the inspected REA browser scenario contract. I did not launch another capture.

**[BELUM TERVERIFIKASI]** WebSocket choice/order, handshake/message schema, heartbeat/reconnect/backoff, bbox polling logic, object mappers, MapLibre style/tile/sprite/glyph URLs, rendering layer types and client caches remain unknown from source inspection. CSP origin allowlists and HTML data attributes are policy/configuration evidence, not code-level proof of runtime behavior.

## Targeted bundle analysis and live UI/network mapping (2026-12-18)

This section supersedes the prior unknowns where local source or the one successful headful run provides evidence. Main files: `assets/app-LTMX4MGU.js` (entry), `assets/lib-VU45A2DT.js` (static-data loader), `assets/lib-2YWNMEIE.js` (MapLibre style), and `assets/lib-TNPY5AS2.js` (network/layer renderers). The browser evidence is `.tmp/trafiklive-rea-headful-evidence.json`. The 200 response served the same app version as the offline artifacts. REA did not provide JS initiator stacks, so action ordering is observed and call-site attribution is from bundle code.

### WebSocket lifecycle and bus state

**[TERVERIFIKASI DARI BUNDLE]** In `app-LTMX4MGU.js`, `C()` constructs `wss://<current host>/api/live`; `Zn({onFrame,onState,onGz})` owns the WebSocket. It sets `binaryType="arraybuffer"`, parses JSON frames, and handles compressed binary frames through the gzip/inflate path with a 4-second bound. No alternate selection sequence for `transit.oyenza.com` or `transit.vantis.sh` appears in this path. Those are CSP permissions only.

The client sends view frames shaped as `{t:"view",b:[west,south,east,north],z:zoom}`. `setView` rounds bbox coordinates to 5 decimal places and zoom to 1 decimal place. Updates debounce for 250 ms, with a maximum wait of about 1,200 ms before flush. A 2-second watchdog closes a socket if open but without server activity for over 25 seconds, or if still connecting after 8 seconds. Reconnect delay is exponential from 1 second to a 30-second cap with 50–100% jitter; a connection stable over 15 seconds resets the attempt counter. Hidden-page handling pauses after 10 seconds and closes the socket; visibility/online events resume/reconnect. No explicit client ping or ping/pong frame was found; server frames serve as observed activity.

**[TERVERIFIKASI LIVE]** In one capture the client sent four view frames and received 30 server frames over about 23.7 seconds. A sent example was `{"t":"view","b":[106.70745,-6.31229,106.95285,-6.0905],"z":11.3}`. Received types included `hello`, `snap`, `delta`, and `feed`; snapshots/deltas had empty arrays because `feed.connected:false` and `buses:0`. Snapshot/delta updates appeared about once per second; feed status about every five seconds. These are observed rates in this short, idle/no-bus window.

`Wn()` maps tuple data: `info:[internalN,id,route,trip,head,kind]`; `pos:[internalN,latE5,lonE5,bearing,ageS,flags]`. The client joins them into a vehicle record with `id,route,trip,head,kind,lat,lng,bearing,ageS,flags,at`. `snap` replaces the set, `delta` updates it, and `rm` removes listed vehicles. This object shape is **[TERVERIFIKASI DARI BUNDLE]** only; no nonempty vehicle record was observed live.

### Bus WebSocket versus HTTP bbox

**[TERVERIFIKASI DARI BUNDLE]** In the active entry, a constant `ti=!1` disables the direct-feed branch (`pt=ti&&(X||feed=direct...)`). `Qn(t)` therefore selects the WebSocket client, not the direct HTTP bbox poller. A separate lazy chunk `lib-M7XADXND.js` contains direct polling code (about 1 second at zoom ≥11, 3 seconds at lower zoom, bbox padded by 25%), but the entry’s false gate means this is dormant in the inspected build. Do not report that cadence/padding as the active bus mechanism.

The URL `/air/v1/live/traffic?bbox=106,-7,107.7,-5.5` belongs to a distinct aircraft layer: it is requested about every 10 seconds, uses a fixed Jakarta bbox, and the bundle gates display by aircraft toggle, zoom ≥7, and intersection with the Jakarta bounds. It is not the bus bbox fallback.

### Exact feed-state and schedule fallback

`Tt()` in `app-LTMX4MGU.js` derives status from browser connectivity, socket state, and feed metadata. Offline connectivity is reported separately; an open socket with an OK feed is live, while a bad feed is down. Before any successful open the client shows loading for up to 8 seconds; later loss becomes reconnecting. `we()` marks feed down for explicit down/offline, reconnecting with a bad feed, or after the relevant 6-second grace. `en()` tests `!pt && feed.ok===false` in this build. **Zero buses alone is not the exact down condition.**

**[TERVERIFIKASI LIVE]** The capture’s `/api/meta` and WS `hello/feed` both reported `ok:false`, `connected:false`, and `buses:0`. The UI on route 1 displayed “Data langsung terputus. Menurut jadwal, bus rute ini datang tiap ~6 mnt.” Route schedule details remained available. This verifies the visible schedule fallback in this state; bundle conditions above establish the client branch. It does not demonstrate whether a live feed with zero buses is considered disconnected.

### Static route, stop and schedule model

**[TERVERIFIKASI DARI BUNDLE]** `lib-VU45A2DT.js` `V()` loads `/api/meta` under a 6-second timeout. The loader can fall back to `/data/static-latest.json` (8-second path) and the code also contains `/catalog/static-latest.json`. It loads versioned `static`, `core`, `rest`, and `patterns` resources and rejects mismatched `core/rest` versions (“static parts do not match”). The bodies were not retained, so the following are mapper expectations rather than independently decoded live payload samples:

- Route summary: `id,short,long,kind,color,text,headway[]`; sort/order metadata is also read.
- Stop summary: `id,name,lat,lng,r[]` (served-route references).
- Packed `rest` stop entries include fields like `brt,id,name,lat,lng,r`; packed coordinate deltas are scaled by `1e5`.
- `rest.trips` and shape arrays provide trip/geometry data; route headway entries are interpreted as intervals.
- `/api/halte/{id}` call sites expect a stop name and `arrivals[]` entries such as `{etaMin,bus,route,...}`. `/api/bus/{id}` expects bus position/trip/next-stop information. These endpoints were not exercised for a selected stop or live vehicle in this capture; their response schemas remain **[BELUM TERVERIFIKASI]**.

### UI-to-network sequence from the controlled scenario

**[TERVERIFIKASI REA HEADFUL]** Scenario order: initial map load → open Rute → select route 1 → open Halte → remain idle ~20 seconds. The app loaded static JSON, `/api/stats`, `/api/news`, map tiles/glyphs and opened `/api/live`; `/api/stats` recurred roughly every 10 seconds. Route selection showed “1, Blok M - Kota” and `Tiap ~6 mnt`; selecting Halte showed nearby stops and requested location availability, but location permission was not granted. No `/api/halte/{id}` detail fetch is claimed because no specific halte was selected. No UI event can be directly tied to an individual transaction using initiator stacks in this REA capture.

### MapLibre sources, rendering and caches

**[TERVERIFIKASI DARI BUNDLE]** `lib-2YWNMEIE.js` function `Y()` returns a MapLibre v8 style object inline. It references same-origin vector tiles `/tiles/idn-base-v1/{z}/{x}/{y}.mvt`, glyphs `/tiles/fonts/{fontstack}/{range}.pbf`, and a building source/layer at zoom 14. No external style JSON or sprite URL is present in this builder; symbol images are added with `map.addImage`.

`lib-TNPY5AS2.js` installs GeoJSON sources (`net`, `halte`, `focus`, `focus-halte`, `path`) through `setData`, with route-line, stop-circle and symbol layers. Bus rendering uses a custom MapLibre WebGL layer (`new bt(...)`, then `map.addLayer(...)`) and interpolates positions in the renderer. Selected entity tags and some focus/location overlays use DOM `MapLibre.Marker` instances. These describe code paths; the no-bus capture did not visually verify a moving marker.

The app entry contains multiple `localStorage` accesses for recent choices/preferences (keys include `bjl.recent`, `bjl.doors`, `bjl.flights`, `bjl.oyen`). No `IndexedDB` or app service worker access was found among the inspected entry and downloaded application modules. In-memory React-style state/data stores are present in the app code, but the framework identity is not confirmed. Hashed assets are immutable-cache resources; static data is versioned. Do not infer a persistent tile cache policy from browser cache headers alone.

### Remaining artifact gaps

**[BELUM TERVERIFIKASI]** The 15-file batch is now locally verified and analyzed below. Remaining runtime gaps are a nonempty bus frame, WebSocket handshake response headers, exact `/api/halte/{id}` and `/api/bus/{id}` responses, and initiator stacks. The headless/nginx rule remains unproven because UA and browser mode/version evidence is not an isolated server-side test.

## Final gap closure from available local sources

### Evidence availability check

**[TERVERIFIKASI HTTP]** The 11 additional JS files and 4 JSON bodies plus matching `.headers.txt` files are now present. Each is HTTP 200 with gzip + chunked transfer; decoded file sizes are recorded in `02-api-and-streams.md`. No body is an HTML 403 page. The current headers have no `Content-Length`; prior REA Brotli capture provides encoded sizes only for core/rest/patterns.

### Protocol completeness in the app entry

**[TERVERIFIKASI DARI BUNDLE]** `app-LTMX4MGU.js` `Zn()` sends `view` messages only on the active branch. `setView()` rounds bbox values to 5 decimal places and zoom to 1 decimal, debounces at 250 ms with 1.2 seconds max wait. If gzip is negotiated the frame gets `enc:"gzip"`; incoming binary frames are gzip decoded with 4-second timeout. The socket watchdog checks every 2 seconds, closes open connections after 25 seconds without a frame and connecting sockets after 8 seconds; retry uses exponential base 1 second to 30-second cap and 50–100% jitter. Stable >15-second sessions reset retry attempts. There is no explicit app ping/pong; incoming frames reset idle activity.

The app switch handles `hello`, `feed`, `snap`, and `delta`, and ignores unknown types. `hello` reads optional `v`, `static`, `feed`, `now`; `feed` updates the feed object and triggers refresh on `ok` changes; `snap` reads `now/info/pos`; `delta` reads `now/info/pos/rm`. The mapper `Wn()` turns `info:[n,id,route,trip,head,kind]` plus `pos:[n,latE5,lonE5,bearing,ageS,flags]` into `id,route,trip,head,kind,lat,lng,bearing,ageS,flags,at`. The exact live frame payload with nonempty buses remains **[BELUM TERVERIFIKASI]**.

The inactive fallback is clearly visible in the entry: `var ti=!1`; `Qn()` chooses `Zn()` when `pt` is false. The app therefore uses WebSocket for buses in this build even though a direct HTTP implementation exists behind the false gate. **[TERVERIFIKASI DARI BUNDLE]** None of the 11 additional chunks contains a literal reference to `wss://transit.oyenza.com` or `wss://transit.vantis.sh`; they remain CSP allowlist values with no client code use found in the analyzed batch.

### Aircraft feed, cache, and MapLibre separation

**[TERVERIFIKASI DARI BUNDLE]** `lib-6XFWYK6O.js` owns the secondary aircraft UI and uses fixed `Ot="/air/v1/live/traffic?bbox=106,-7,107.7,-5.5"`, `rt=1e4`, `Tt=6e4`. The traffic request is `no-store`, aborts at 12 seconds, and polls on a 10-second cadence adjusted for request duration. Aircraft display is enabled only when the layer is on, the page is visible, zoom is at least 7, and map bounds intersect Jakarta’s fixed bbox; the code applies no request bbox rounding or max zoom. It filters stale/invalid records and interpolates position between observations. The airport board helper caches each airport promise/data in memory for 15 minutes; it fetches `/data/jakarta-{CGK|HLP}.json` and falls back to `/flights/{airport}.json` with `cache:"no-cache"` and a 6-second timeout.

The captured response body schema is `{gen,serverTime,bbox,aircraft,uncovered}`. Aircraft sample records carry identifiers/source, callsign/registration/type/category, coordinates, altitude/on-ground/speed/track/vertical rate, squawk/emergency, observation/update timestamps, estimated/stale flags, quality/family and airline code. `lib-6XFWYK6O.js` converts them into flight objects and a separately controlled MapLibre overlay. At high zoom (the imported scene path is gated above zoom 14.4), it lazily imports `lib-YTOMSGRT.js` to render a city/airport aircraft scene; ordinary icons/labels are DOM overlay elements. The `ADS-B © adsb.lol` / ODbL label is the source shown in client UI; the backend’s actual acquisition path is not proven by that attribution.

For transit static data, `lib-VU45A2DT.js` builds parsed structures in memory and checks `core.v === rest.v`; `E()` cumulatively decodes packed stop lat/lng deltas by dividing by `1e5`. Routes normalize IDs, kind, colors and headway arrays; `halte` stop records normalize ID/name/routes. The loader uses versioned URLs and default fetch caching; fallback latest pointers request `cache:"no-cache"`. The module contains no explicit localStorage, IndexedDB, service worker, manual ETag header, or conditional HTTP code. Browser/HTTP cache behavior can still use response ETags, but app-level ETag handling is not established.

### Route-to-schedule fallback mapping

**[TERVERIFIKASI DARI BUNDLE]** Route detail uses parsed static route/headway/stop data even when feed state is down. In `app-LTMX4MGU.js`, `Tt()` distinguishes `offline`, `loading`, `reconnecting`, `live`, and `down`; `we()` treats explicit down/offline or reconnecting with an explicit bad feed (or after a 6-second grace) as degraded. `en()` tests a false `feed.ok`; `buses===0` alone is not the condition. On a degraded route detail, the UI labels schedule estimates and retains the route stop sequence. Headway helpers `ka(route, now)` and `je(route, now)` find the next service minute in route `headway[]` and use `hn()` to map schedule time. `days` is present in route records as service-day metadata. The available mapper in `lib-VU45A2DT.js` includes route colors/labels, `headway[]`, stop-to-route IDs, `shapes`, and `trips`; app UI maps these to route/detail rows. The capture verified route 1 (“Blok M - Kota”), `~6 mnt`, with the notice “Data langsung terputus. Menurut jadwal, bus rute ini datang tiap ~6 mnt.”

Stops view’s nearby lookup requires location permission and is separate from static schedule rows. `app-LTMX4MGU.js` call sites for `/api/halte/{id}` poll/refresh detail arrivals every 20 seconds in a nearby panel and use timeout/abort handling; bus detail calls `/api/bus/{id}` on a 10-second interval. No particular stop or bus detail was selected in the captured run, so these endpoint payload schemas are bundle expectations, not live-verified facts. Route schedule fallback remains usable independently of those live detail endpoints.

### Remaining limitations

**[BELUM TERVERIFIKASI]** Still outstanding: nonempty bus `snap`/`delta` contents; WebSocket handshake status/headers; exact live stop/bus endpoint bodies; aircraft feed server-side upstream; browser’s actual conditional ETag round-trip; and seven transitive JS modules plus underground/Halloween assets not present locally. The 15 newly supplied files have been inspected and are covered in this document and `02-api-and-streams.md`.

## Additional chunk behavior from the 11-file batch

**[TERVERIFIKASI DARI BUNDLE]** Static scan of all 11 files found no literal `wss:`/`ws:` origins or `new WebSocket`, `indexedDB`, service worker, or Worker usage. The exact alternate CSP origins are not referenced. Chunk capabilities:

| Chunk | Behavior and evidence |
|---|---|
| `lib-3D66IPTY.js` | Exports `mountSearch`; combines route/halte/bus search and selects a route/stop/bus from results. `lib-LJUB57QO.js` is a small re-export of `normalize`, `buildIndex`, `covers`, `search`. Search core `lib-7AE75YNA.js` is a missing import. |
| `lib-E4YH4VVH.js` | Vendored HLS.js module (exports HLS controllers, `XhrLoader`, `isSupported`); it has internal timers but no target API URL or literal stream URL. The CCTV UI’s concrete playlist/stream response is not captured. |
| `lib-HVB4MS46.js` | News pane; `K(vote)` POSTs `/api/news/vote` with JSON `{id,v}`, `credentials:"omit"`, `cache:"no-store"`, then updates `yes/no`. Stores per-item vote under localStorage prefix `bjl.news.v.`. Endpoint status/body were not captured live. |
| `lib-IJUDIW6K.js` | Exports `mountAbout` and `mountLayers`; layer settings include the aircraft toggle. Presentation/controller code, no new data endpoint. |
| `lib-K4FTM2NM.js` | CCTV camera map: no-store reads `/api/cctv/anchors.json`, `/api/cctv/spots.json`, `/api/cctv/sightings.json` and generated thumbnail paths. `at()` retries sightings after 5 s on success or 30 s after error; spots refresh after 60 s initially then at 10-minute threshold; anchors refresh on a 30-second threshold. MapLibre GeoJSON source `kamera` clusters at radius 30 through zoom 15, with camera/halo/dot layers. Recent sightings animate circle radius/opacity at 120 ms unless reduced motion is preferred. |
| `lib-KIWIKD7Y.js` | Lite CCTV anchor path reads `/api/cctv/anchors-lite.json` with `cache:"no-store"`; normal refresh 60 s, error retry 10 min. Freshness threshold is 5 min and records older than 3 h are discarded. Parser `w(rows,spots)` turns compact rows into camera/map objects. |
| `lib-PT3NR5CW.js` | Aircraft tracker (`createTracker`); requests `/flights/{airport}.geojson` with 6 s abort for aerodrome polygons, then falls back to runway threshold geometry. Adds MapLibre GeoJSON source and airport/field fill, line and apron layers. Aircraft 3D layer implementation is in `lib-YTOMSGRT.js` (a thin `makeScene` re-export); multiple imported renderer modules are absent. |
| `lib-RMV4SLAM.js` | Underground transit visualization. `Ne()` lazily fetches `/assets/asset-underground-v1-UHUBQPD7.json`, memoizes the promise in module memory, and aborts at 15 s. It hides conflicting basemap layers and installs underground/train layers; rendering uses animation frames plus a one-second update timer. Referenced pack and 3D helper chunks are absent. |
| `lib-SFSMGFV5.js` | Seasonal Halloween DOM overlay; uses localStorage keys `bjl.hw` and `bjl.hw.candy`, asset images and timers/visibility handlers. No API calls. |
| `lib-YTOMSGRT.js` | 255-byte re-export of `makeScene` from the aircraft renderer dependency graph. |

**[TERVERIFIKASI DARI BUNDLE]** These are code paths and inferred endpoint roles only; their requests were not part of the home-page headful capture. For the CCTV and news endpoints, HTTP status, live payloads, camera stream format and auth remain **[BELUM TERVERIFIKASI]**. The HLS library alone does not establish an active `.m3u8` URL or confirm that the user-facing CCTV page uses it in this build.
