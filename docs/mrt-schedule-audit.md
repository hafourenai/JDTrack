# MRT Jakarta timetable audit

The operator's [departure timetable](https://www.jakartamrt.co.id/jadwal-keberangkatan) publishes regular weekday and holiday departures per station and direction, to the second. The page uses a public station-data endpoint. This audit does not change the static bundle, database, or simulation.

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m scripts.mrt_schedule_audit --capture
.\.venv\Scripts\python.exe -m scripts.mrt_schedule_audit --audit .tmp/<snapshot>.json
```

Capture makes one ordinary read per station, sequentially, with a pause. It stops on any failed response. It saves only the station timetable, retrieval date, source URL and response hashes; no cookies or credentials. Snapshots are local and ignored by Git.

The audit links uniquely matched adjacent departure timestamps within a 45–300 second screening window, and refuses ambiguous links. The window is an audit assumption, not an operator running-time rule. The resulting sequences are inferred; train IDs, terminal arrival times, and service dates are not published by this endpoint.

On 2026-12-31, the regular tables covered all 13 stations, with 6,024 source departures and 504 inferred sequences across both day types and directions. The unusual first/last short turns must be preserved. The operator announced [special New Year hours](https://jakartamrt.co.id/berita/mrt-jakarta-perpanjang-jam-operasional-dan-berlakukan-tarif-khusus-rp100-saat-natal-2026-dan-tahun-baru-2027); the ordinary tables do not establish the actual service calendar. Do not publish regular tables as date-verified schedules or invent terminal arrival times.

The official [journey planner](https://www.jakartamrt.co.id/rencana-perjalanan) also returned no next departure for Dukuh Atas to Bundaran HI at 00:30 on 2027-01-01, despite the holiday extension announcement. Its duration is a rounded journey estimate, not a station arrival timestamp. Neither source can establish the extra trains or terminal arrivals.
