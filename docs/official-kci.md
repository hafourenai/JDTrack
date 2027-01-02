# KCI regular timetable

Build offline from the reviewed December geometry bundle. Use a fresh destination.
The reviewed January 2-7, 2027 window includes Isra Mikraj on January 5.
See [SKB 1205/2026, 3/2026, 2/2026, page 4](https://www2.kemenkopmk.go.id/sites/default/files/pengumuman/2026-09/SKB%20Libur%20Nasional%20dan%20Cuti%20Bersama%20Tahun%202027.pdf#page=4)
and the [government announcement](https://kemenkopmk.go.id/index.php/pemerintah-tetapkan-18-hari-libur-nasional-dan-8-cuti-bersama-tahun-2027).
Only 35 marked rows are excluded on weekends and national holidays.
Cuti bersama alone does not cancel trains. Require a dated operator notice
for special hours, additional services, or other exceptions. The builder
rejects conflicting holiday lists within this window. For dates beyond it,
review national holidays separately and supply all dates via --holidays.

```
python -m scripts.build_official_kci data/static-kci/2026-12-31-gapeka-fallback .tmp/kci-review --start 2027-01-02 --end 2027-01-07 --holidays 2027-01-05
python -m pytest tests/test_official_kci.py
```

The SHA-256 URN pins the exact local JSON. PDF hashes, printed rows, remarks,
and the Nambo cross-check are inside it. A new revision requires a new audit.
Only the trips array supplies service. Merak needs independent geometry.
The builder replaces old planning templates for covered routes in the new
bundle. Dated snapshots remain intact and take priority per route and day.
The original bundle remains available for historical windows. The integration
test needs the local base named above and skips if it is absent.

The existing gapeka_planned wire type carries bounded per-trip evidence.
Check source_label for the KCI publication. One printed time gives a single
simulation anchor with zero assumed dwell. No separate arrival is published
at intermediate stations. Ls is excluded from passenger events. Full Racket
uses two linked legs at KPB, with independent printed clocks and no invented
position during the gap. Airport number pairs share a single template.
The two passenger origin notes trim non-boarding segments. Times past midnight
remain attached to the originating service date in WIB.

## Runtime dwell estimates (kci_dwell_v1)

The Dec 7 KCI single-clock tables in data/official/kci-2026.json are the
authority. The importer duplicates a clock into both columns for storage.
Only that pinned source uses this model. Different clocks or arrival_explicit
preserve an actual pair. Terminal arrival, links, boarding notes, dated
overrides, pass-through exclusions and departure boards are unchanged.
The [GTFS stop times reference](https://gtfs.org/documentation/schedule/reference/#stop_timestxt)
distinguishes arrivals and departures. It supplies no dwell constants here.

Simulator and itinerary use the same derived copy. For 1,243 reviewed trips
16,505 intermediate calls have estimated dwell. Reserve at least the larger
of distance / speed + 24 s and distance / (0.85 × speed) for motion, rounded
up, allowing for the simulator ramps. Use the lower of the pattern cap and
26 m/s, a modeling ceiling, not a measured local limit. If less than 10 s
remains, leave the anchor alone. Budget up to 30 s for normal stops and
60 s at selected busy junctions (MRI, THB, DU, DP) as heuristic defaults.
Depok toward Jakarta Kota allows up to 120 s based on a rider observation,
not a published rule. KA 1183 has 360 s from Citayam over 5.176 km,
giving 07:04 estimated arrival and 07:06 published departure.

Only the matching unlinked Depok start KA 1181, 07:01 (page 1, row 32),
uses a low-confidence stationary readiness estimate from 06:50 based on
the rider example. No depot movement, boarding guarantee or equipment
assignment is inferred. Staging advances only the simulator event.
The API keeps estimates separate from official clocks. Downstream modeled
arrivals carry the current delay while the next-stop sample remains valid.
These are deterministic approximations, not measured observations or GPS.
