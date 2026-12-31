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
