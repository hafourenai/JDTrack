# KCI regular timetable

Build offline from the reviewed December geometry bundle. Use a fresh destination.
The example is a local QA window only. The final flag explicitly supplies an empty
national-holiday list for that example. Before operational use, check the operator
updates and supply all national holidays in the selected window as ISO dates
after --holidays. This tool does not fetch a calendar or modify a running service.

```
python -m scripts.build_official_kci data/static-kci/2026-12-31-gapeka-fallback .tmp/kci-review --start 2027-01-02 --end 2027-01-07 --holidays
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
