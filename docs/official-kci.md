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
