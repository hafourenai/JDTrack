# Transjakarta static review, 2 January 2027 WIB

[GTFS Static Transjakarta](https://ppid.transjakarta.co.id/informasi/berkala)
© 2026 PT Transportasi Jakarta, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
[Public download](https://ppid.transjakarta.co.id/informasi/berkala/gtfs), 4,291,512 bytes.
SHA-256 `6e494603b318cc32b614dc82123521fae31d9325f32898fd41e20fe5f59a8c01`.
JDTrack converts identifiers, projects stops in sequence, filters paths and groups intervals.
The date above identifies retrieval. The ZIP has no feed_info publication date.

## Reproduce locally

Use a fresh output directory. The example takes the separate KCI holiday review bundle.

```
python -m scripts.build_tj_static .tmp/tj-20270102/feed.zip .tmp/official_kci_gx0_brhr/review-skb .tmp/tj-20270102/review-dp
python -m pytest tests/test_tj_static.py tests/test_official_kci.py
```

The integration test uses those local paths. The builder retains rail data and the dated board.
It replaces old TJ layers only in the new copy and drops links to obsolete TJ patterns.
No new vehicle templates or stop-time events are written. Review any new release before
updating the checksum, service assumptions, catalogue exceptions and tests.

## Findings

- 242 bus routes, 8,270 stop records, 7,890 referenced IDs, 25,870 stop-time rows,
  697 trips with 697 referenced shapes. One incomplete orphan shape row (h) ignored.
  Two stop distances missing and 10 patterns with non-monotonic source distances.
  Reprojected ordered stops using JDTrack loop-aware matching. Reject coordinates
  outside the regional bounds, jumps over 2.5 km and projected offsets above 120 m.
  JAK.30-R01 failed the offset check. Retained 696 patterns, 7,861 stops, 242 routes.
- All trips reference frequencies. Of 750 windows, 749 have exact_times=0 and
  only JAK.20-R02 has exact_times=1. After screening, 748 approximate windows and
  one fixed window remain. Show only origin windows and spacing. The end is exclusive.
  See the [GTFS reference](https://gtfs.org/documentation/schedule/reference/#frequenciestxt).
- Four of seven service IDs are used. SH daily (602), HK weekdays (57), HM Sunday (31),
  HL weekends (7), all dated 2004-01-15 through 2028-12-31, Asia/Jakarta.
  No calendar_dates exceptions. The long range does not establish daily operation.
  224 routes have windows on Saturday, 225 Sunday and 239 weekdays.
  No holiday or cuti bersama override inferred. The 31 December New Year diversion
  is not carried forward. Require dated operator notices for temporary changes.
- [Operator catalogue](https://www.transjakarta.co.id/rute) has 244 captions and
  240 codes after normalizing JAK punctuation, spaces and case. 236 codes overlap.
  Catalogue only D21, JAK110B, S21, S22. Feed only 1X, 7X, 8P, S12R, S14R, S31R.
  Code overlap does not verify individual stop sequences. No inferred shapes for
  catalogue-only codes. No 2023 city dataset, private dashboard or real-time API used.
