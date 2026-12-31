# GAPEKA 2026: official timetable baseline audit

Source: [KP-DJKA 116 Tahun 2026, Jawa](https://djka.kemenhub.go.id/uploads/202611/KP%20DJKA%20116%20TAHUN%202026%20GAPEKA%20JAWA.pdf), effective 1 Dec 2026. PDF 61,479,133 bytes, 1887 pages, SHA-256 `5149c60ca7a739081bf32e13779bd574f89f2e4665fb5e2b1dcda247899710a4`. Retrieved 31 Dec 2026. No third-party private API or session is used.

The audit parses the official printed commuter line tables, preserving page numbers, exact time tokens, speed columns, and untimed / pass-through markers. Counts: 386 Bogor, 388 Cikarang, 206 Rangkasbitung, 124 Tangerang, 64 Tanjung Priok, 140 Basoetta table legs (not necessarily individual passenger trips). 1,308 tables, no missing/malformed sequences in these six sections. 9,760 timed passenger rows, 9,454 untimed stopping rows, 1,429 passage rows. The document does not verify a specific service day. F-suffix facultative trips are excluded from the pilot; 140 Basoetta legs require separate joining/review and the existing KCI airport overlay remains untouched.

Geometry: existing railway shapes, add Jatake from the existing public OSM node, build Cikarang north via Pasar Senen and Tanjung Priok from named rail ways with station snaps under 30 m, no large detours or loops. Tanjung Priok data [© OSM contributors](https://www.openstreetmap.org/copyright), ODbL, saved in `data/real/krl-tanjung-priok/raw_overpass.json`. Same station IDs retained; raw OSM station/platform coordinates may differ from existing stop positions. Jatake passenger boarding verified [KAI Commuter](https://www.kci.id/index.php/informasi-publik/berita/stasiun-jatake-setelah-empat-hari-beroperasi-telah-melayani-lima-ribu-lebih-pengguna-commuter-line).

## Offline audit and JDTrack QA bundle

From the repo root. Use the exact official PDF, not the copy of another site's data.

```powershell
.\.venv\Scripts\python.exe -m pip install --no-deps --target .tmp/gapeka-pdf-reader pymupdf==1.26.7
$env:PYTHONPATH=(Resolve-Path .tmp/gapeka-pdf-reader).Path
.\.venv\Scripts\python.exe -m scripts.gapeka_schedule_audit .tmp/KP-DJKA-116-2026-GAPEKA-JAWA.pdf --output .tmp/gapeka-2026-planned.json
.\.venv\Scripts\python.exe -m scripts.gapeka_schedule_pilot .tmp/gapeka-2026-planned.json --date 2026-12-31 --existing data/static-kci/2026-12-31-kci-lrtj-basoetta-audited --snapshot data/openkrl/manual_snapshots/kci-2026-12-31-8cb818ce90007fb8.json --output .tmp/gapeka-dec31-audit.json --qa-bundle .tmp/gapeka-dec31-qa-bundle
```

The pilot preserves printed arrival and departure times. Untimed stops receive distance-based interpolated times and per-stop `time_estimated` flags, not official timestamps. No invented car counts. Passenger stops only, including Jatake/JIS only when the official source indicates a stop. Pass-through rows remain in the raw audit. Four planned trips fail geometry: cross-line transfers or geometry mismatch; they remain excluded, not silently forced onto a track.

Independent QA for a hypothetical 2 Jan 2027 (not a claim of actual service): 373 Bogor, 388 Cikarang, 193 Rangkasbitung, 122 Tangerang, 64 Tanjung Priok; 1,140 candidates and 375,962 motion checks. A same-day KCI snapshot takes whole-line precedence over PDF plans. Dec 31 experiment keeps actual KCI Bogor, Cikarang, Basoetta and LRTJ; 379 additional candidates on the remaining three lines, 98,027 motion checks. Exact-ID snapshot comparison: 558 matches, 58 unique snapshot-only/other IDs; 5,136 identical of 5,139 comparable printed time anchors. Snapshot times are not overwritten.

The QA static bundle is deliberately **not production service**. It is generated with production trust filtering still enabled, candidate routes remain untrusted, and the existing audited trips and stop times must compare equal after trust filtering. GAPEKA is a baseline; verify the operator's actual service day/holiday exceptions before publishing a planned trip as a day's schedule. Do not activate a recurring timetable on 31 Dec/1 Jan solely from GAPEKA. Do not deploy this QA bundle to VPS or start any local web listener.

Additional finding: PDF pages 1796–1803 include planned rolling-stock rotation diagrams with SF and series. Page 1804 lists aggregate fleet readiness. These can be reviewed as *planned* formations, not proof of the actual formation on a specific service day. The pilot does not set verified carriage counts.

## Approved fallback rollout (31 Dec 2026)

User explicitly approved planned GAPEKA fallback. Build a separate active bundle:

```powershell
.\.venv\Scripts\python.exe -m scripts.build_gapeka_fallback .tmp/gapeka-2026-planned.json --base data/static-kci/2026-12-31-kci-lrtj-basoetta-audited --start 2026-12-31 --end 2027-01-07 --exclude 2027-01-01 --output data/static-kci/2026-12-31-gapeka-fallback
```

1,140 recurring planned templates with a deliberately short review window, no facultative/extra trips, no independent Jan 1 fallback. Runtime per-trip provenance `gapeka_planned` is separate from the existing route metadata and schedule-only, not GPS. Whole-line/date snapshot precedence is enforced even for a partial capture. Original 795 dated templates are kept exactly. GAPEKA itinerary and station board identify planned times and mark untimed stations with ~. An expired or excluded day cannot unlock a new planned departure; legitimate midnight continuation from previous service day remains possible. Rebuild with updated official evidence before extending the window.
