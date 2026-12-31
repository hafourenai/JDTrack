# Manual KCI timetable pilot

This workflow imports a user-exported, sanitized HAR and runs a schedule-based simulation without modifying the normal static bundles, PostGIS, Redis or deployment. The HAR is not a reusable authentication session. Do not collect or replay cookies, authorization tokens or challenges, and respect HTTP 429 and operator access restrictions.

## Capture and validate

1. Open the public KCI timetable in a normal browser. Open DevTools Network and use the timetable interface.
2. Export a sanitized HAR after the schedule responses have loaded. Keep the HAR private and local.
3. Import one or more HAR files from the same or different capture days. The importer keeps only allowed KCI timetable fields, deduplicates successful rows, and writes a hashed JSON file under `data/openkrl/manual_snapshots/`. That directory is ignored by Git.

From the project root in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m scripts.capture_krl_har "C:\path\to\first.har" "C:\path\to\second.har"
.\.venv\Scripts\python.exe -m scripts.kci_snapshot_pilot "data\openkrl\manual_snapshots\kci-YYYY-MM-DD-HASH.json" --date YYYY-MM-DD --at 10:30
.\.venv\Scripts\python.exe -m pytest -q
```

### Extend the same-day snapshot without overwriting entries

For a later sanitized capture, pass the existing snapshot first. Identical records are skipped.
Conflicting schedules preserve the first record and list the conflicting date/endpoint/ID
for review. New trains/boards are added and new dates stay separate. The original JSON file
is not modified; the merged snapshot has a new content hash. Re-review any service-day sidecar
for the new hash before building a dated overlay.

```powershell
.\.venv\Scripts\python.exe -m scripts.capture_krl_har --base-snapshot data/openkrl/manual_snapshots/kci-2026-12-31-8cb818ce90007fb8.json "C:\path\to\additional.har"
```

Start with Tanah Abang/Serpong/Parung Panjang (Rangkasbitung), Duri/Batu Ceper (Tangerang),
Jakarta Kota/Kampung Bandan (Priok and northern Cikarang branch), then Jatinegara/Bekasi/Cikarang
and Depok/Bogor/Cibinong or Nambo. Pick the full timetable period and both directions.
The station list is a practical coverage guide, not a guarantee of every short turn.
The importer reports per-line itinerary counts and missing itineraries referenced by captured
station boards. A details-only export cannot prove full network coverage.

The pilot currently matches Bogor (including the Nambo branch) and Cikarang itinerary stop sequences to contiguous existing rail patterns. It treats the one source timestamp at each intermediate stop as a departure anchor for this preview and estimates arrival/dwell from available travel time (0â€“20 seconds). Terminal timestamps are unchanged. An opt-in 120 km/h visual QA envelope adapts the interpolation ramp, not the timetable. This envelope is not a certified KCI operational speed limit. A segment whose average speed already exceeds the envelope is rejected, not silently retimed.

The timestamp of a successful capture does not prove the timetable applies on that service date. The preview remains synthetic/estimated and is not actual GPS or confirmed train operations. Do not publish scraped data until applicable source permissions and service-date coverage, including weekends and holidays, are verified.

## Next integration step

Keep the existing map geometry and simulator. Add an explicitly enabled, date-specific KCI schedule source for a local/staging preview. It must not automatically replace normal schedules or recur weekly from a single capture. Preserve source timetable anchors and expose source/capture freshness and estimated-position status. Add other lines only after their complete stop sequences and calendars pass the same checks. Do not deploy from this pilot alone.


## Local web replay

From PowerShell in the project root:

```powershell
.\scripts\start_kci_web_preview.ps1 -Snapshot "data/openkrl/manual_snapshots/kci-YYYY-MM-DD-HASH.json" -Date "YYYY-MM-DD" -At "10:30"
```

Open http://127.0.0.1:3011 in your browser. The header says PREVIEW KCI; the local API runs on port 8011 and uses MemoryStore with the normal WebSocket protocol. Simulated vehicles are visible by default in preview only. It never connects to PostGIS or Redis and does not expose crowd sharing. Normal production settings and data are unchanged. Replay advances from the selected date/time; stop it using the process-tree commands printed by the starter. Do not deploy this local server publicly.


## Normal application integration (explicit opt-in)

Build a separate versioned snapshot directory from the sanitized HAR data and the normal static feed. This replaces the captured Bogor/Cikarang trips and preserves other route geometry. Following the 31 December audit, unaudited timetable entries are excluded from the generated active overlay; the raw baseline remains intact. It refuses unmapped trips and requires explicit acceptance of partial coverage. Example:

```powershell
.\.venv\Scripts\python.exe -m scripts.build_kci_overlay data/openkrl/manual_snapshots/kci-YYYY-MM-DD-HASH.json --date YYYY-MM-DD --output data/static-kci/YYYY-MM-DD --allow-partial
```

Choose a **new** output directory on each rebuild. The script does not overwrite `data/static`, query KCI, or write PostGIS. The date is a replay/selection scope, not a certified operator service date. For targeted routes, old synthetic trips are removed from the overlay, and the new trips are constrained to exactly the capture date, including an overnight tail when applicable. No weekly repetition and no historical timetable fallback is fabricated. A new capture is required for a new date. Other routes may produce estimated vehicles only after bounded, verified schedule evidence is available; unaudited calendars remain inactive.

Use the same overlay directory for both the regular API and simulator. For a local test using the usual local Redis (only if that Redis belongs to this test environment), in **two separate PowerShell terminals** set:

```powershell
$env:STATIC_DIR = (Resolve-Path 'data/static-kci/YYYY-MM-DD').Path
$env:SIM_USE_SNAPSHOTS = '1'
# In API terminal:
.\.venv\Scripts\python.exe -m uvicorn backend.api.main:app --host 127.0.0.1 --port 8000
# In simulator terminal (set the same environment first):
.\.venv\Scripts\python.exe -m backend.workers.transit_simulator
```

Use an isolated Redis for testing; do not run a second simulator against a production Redis. In the regular map, enable **Simulasi armada**. The snapshot is labelled **Estimasi posisi - snapshot KCI** with date and partial coverage. Train numbers are shown only for matching dated snapshot vehicles; official ETA stays hidden. The station schedule panel displays a dated table derived from the same source; it remains a partial snapshot rather than confirmed departures. Other routes show an unavailable message until their actual schedules have been validated; historical Open-KRL rows are retained for offline review only.

For deliberate staging activation, set `KCI_OVERLAY_DIR` to the built directory on that host, and layer `compose.kci-snapshot.yml` after `compose.staging.yml`. This mounts the same static data read-only into both API and simulator and selects snapshot mode. Keep the existing deployment runbook, authorization, backup and review process. Do not use this override by default or publish KCI data without checking source reuse rights. Omitting the override restores the normal configuration; restart both services together on any dataset switch and allow stale simulated vehicle cache entries to expire. Neither raw HARs nor generated KCI snapshots/overlays are included in Git or Docker build context.


### After-midnight service-date evidence

A first timestamp such as 00:17 is ambiguous: it can mean the civil capture date or the next morning of an extended service day. Do not shift all early trains or use a recurring weekday guess. A reviewed local sidecar beside the sanitized snapshot, named `<snapshot-name>.service-days.json` (replace the `.json` suffix), can explicitly assign already-captured early-departing train IDs to the next civil day. It requires the exact `capture_date`, SHA-256 of the unmodified snapshot as `snapshot_sha256`, a unique list `next_day_train_ids`, and supporting HTTPS URLs under `sources`. The pilot, overlay builder and web replay read it automatically and reject a mismatched hash, unknown trip, or non-early first timestamp. This is reviewed date-placement evidence, not a verification of the entire operator calendar. Board rows after midnight are marked (+1 hari). Do not alter the source snapshot or add train itineraries from a news list.

## Active timetable audit (31 December)

Normal API/worker processes now enforce the strict schedule policy by default. See `docs/timetable-audit-2026-12-31.md` for the dated evidence and exclusions. Build the current local audited bundle at a new directory such as `data/static-kci/2026-12-31-audited`. The result has 579 capture-scoped KCI trips; the 36,294 unreviewed baseline trips are not part of its active timetable. If the audited overlay is not mounted, the production worker will not simulate the old unverified KRL/MRT/LRT/TJ schedules; existing real GPS and crowd telemetry remain eligible. Historical static rest files are not published by the normal API. Never copy the raw HAR or reviewed local data to a public repository.

## Itinerary inspector and formation evidence

Both the vehicle inspector and snapshot station departure board can open the
date-scoped trip details. The normal API endpoint is
/api/kci/trip?vehicle_id=<exact WebSocket vehicle_id>; it reads only an
audited mounted KCI bundle and rejects unmatched dates and legacy trips.
The source timestamp at every captured station is displayed unchanged (WIB,
with +1 day markers for overnight service). Intermediate arrivals labelled
~ are model estimates derived from available dwell time, not an independently
published KCI arrival time or GPS-based ETA.

The 31 December KCI snapshot does not contain the actual number of cars.
The former ten-car placeholder is not evidence. The map uses an elongated, zoom-responsive
unsegmented train symbol for unverified formations and distinct separated
car shapes when a future trip has an explicitly verified car_count. Do not
assign a count by train number, route or educated guess.
