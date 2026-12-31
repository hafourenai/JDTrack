# LRT Jakarta official timetable snapshot overlay

Operator schedule: <https://www.lrtjakarta.co.id/schedule>. Its public route search reads `POST /api/schedules/get` with origin and destination station IDs. This is a public timetable lookup, not a login/session replay. The importer reads the station list and two terminal-to-terminal results only. It stops on errors/rate limits and does not retry. Each source response is hashed. The operator supplies separate arrival and departure values at each stop; these are scheduled values, never GPS.

On 31 December 2026 the operator published 94 Kelapa Gading → Manggarai and 97 Manggarai → Kelapa Gading departures, all 11 stations. The route was confirmed fully open by the Jakarta government on [28 December 2026](https://www.jakarta.go.id/siaran-pers/7354-SP-HMS-12-2026). [Dishub's 30 December announcement](https://dishub.jakarta.go.id/dukung-perayaan-malam-tahun-baru-2027-di-bundaran-hi-dan-monas-dishub-dki-terjunkan-2-171-petugas-dan-siapkan-rekayasa-lalin-di-30-titik/) confirms adjusted services for the New Year. The route search shows today's timetable, but its public data has no explicit service-date identifier. An audited overlay therefore retains the exact capture date only, with separate provenance `lrtj_snapshot_unverified`. It never rolls these special schedules into the next ordinary day. Eleven departures before 05:00 were excluded: the date of those independent early-morning rows is ambiguous. Four late trips retain their own after-midnight continuation. There are 180 usable trips, 1,980 stop rows, and no invented train numbers or formation counts.

## Capture

```powershell
.\.venv\Scripts\python.exe -m scripts.lrtj_schedule_overlay --capture --output .tmp
```

## Geometry

Existing `data/real/lrt-jakarta/raw_overpass.json` covers the first six stations. Download the supplemental public [OpenStreetMap](https://www.openstreetmap.org/copyright) data covering the operating extension, independently of timetable capture. Use the following single query in Overpass; save the JSON in `.tmp/lrt-jakarta-extension-overpass.json`:

```text
[out:json][timeout:25];(way[railway=light_rail](-6.230,106.835,-6.180,106.897);node[railway~"station|halt"](-6.230,106.835,-6.180,106.897);node[public_transport=station](-6.230,106.835,-6.180,106.897););out body;>;out skel qt;
```

The geometry builder matches each published station to its LRT Jakarta OSM namesake (not KRL/Jabodebek stations), excludes depot/siding ways, verifies a continuous non-looping path, requires station snaps within 40 m and checks total corridor length. The initial test matched all 11 stops within 8.4 m; the continuous geometry is 11.64 km between station centers. A small directional separation is visual only, not an assertion of track assignment. Geometry © OpenStreetMap contributors, ODbL.

## Build a new dated overlay

```powershell
.\.venv\Scripts\python.exe -m scripts.lrtj_schedule_overlay `
  --snapshot .tmp/lrtj-official-2026-12-31-85f752f952945e72.json `
  --base data/static-kci/2026-12-31-audited-v2 `
  --geometry data/real/lrt-jakarta/raw_overpass.json .tmp/lrt-jakarta-extension-overpass.json `
  --output data/static-kci/2026-12-31-kci-lrtj-audited --allow-partial
```

Use a new directory; never overwrite the base. The KCI board, trips, source evidence and route/pattern geometry are preserved. All other unaudited schedules remain filtered. This creates local static data only and does not change production, DB or CCTV. Simulated positions use the existing schedule index and stop-relative motion. The next running day needs new official data. The read-only normal API `/api/lrtj/trip?vehicle_id=...` exposes scheduled times (seconds from capture-date midnight, including values over 86400 for continuation). It returns null arrival at origin and null departure at the terminal, because those source fields do not exist. IDs are local trip identifiers, not fleet numbers.

MRT has 6,024 official regular station departures but not terminal arrival times or a verified holiday service-day timetable; keep its estimates disabled until those limitations can be accurately represented. LRT Jabodebek's official station schedules were inaccessible from available endpoints; TransJakarta official GTFS is mostly frequency-only and cannot support individual scheduled vehicle locations.
