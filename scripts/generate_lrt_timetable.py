"""Generate full-day LRT operational timetables (05:30–22:30 WIB, 2 directions).

Supports:
- `lrt-jabodebek-cb` (Harjamukti – Dukuh Atas, 12 stations, 6 cars)
- `lrt-jabodebek-bk` (Jatimulya – Dukuh Atas, 14 stations, 6 cars)
- `lrt-jakarta` (Pegangsaan Dua – Velodrome, 6 stations, 2 cars)
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from scripts.jabodetabek_catalog import (
    LRT_JABODEBEK_BK,
    LRT_JABODEBEK_CB,
    LRT_JAKARTA,
    RailPreset,
    format_hhmmss,
    write_fallback_geometry,
    write_timetable_csv,
)

DEFAULT_START_SEC = 5 * 3600 + 30 * 60   # 05:30:00 WIB
DEFAULT_END_SEC = 22 * 3600 + 30 * 60    # 22:30:00 WIB
DEFAULT_DWELL_SEC = 30

# Realistic inter-station run times (seconds) matching real LRT operations
LRT_SEGMENT_RUN_SEC: dict[str, tuple[int, ...]] = {
    # 11 segments across 12 stations (~42 min end-to-end incl. 30s dwells)
    "lrt-jabodebek-cb": (240, 130, 140, 270, 120, 110, 130, 140, 100, 130, 140),
    # 13 segments across 14 stations (~45 min end-to-end incl. 30s dwells)
    "lrt-jabodebek-bk": (160, 130, 110, 170, 210, 120, 120, 110, 130, 140, 100, 130, 140),
    # 5 segments across 6 stations (~13 min end-to-end incl. 30s dwells)
    "lrt-jakarta": (120, 130, 130, 125, 115),
}

LRT_PRESETS: dict[str, RailPreset] = {
    "lrt-jabodebek-cb": LRT_JABODEBEK_CB,
    "lrt-jabodebek-bk": LRT_JABODEBEK_BK,
    "lrt-jakarta": LRT_JAKARTA,
}


def lrt_headway_sec(preset_name: str, dep_sec: int, *, weekday: bool) -> int:
    """Peak vs off-peak/weekend headways for Jabodebek & Jakarta LRTs."""
    if preset_name == "lrt-jakarta":
        return 600  # 10 min consistent headway
    if weekday and ((7 * 3600 <= dep_sec < 9 * 3600) or (17 * 3600 <= dep_sec < 19 * 3600)):
        return 480  # 8 min during weekday peak
    return 900      # 15 min off-peak & weekend


def _departure_times(preset_name: str, start_sec: int, end_sec: int, *, weekday: bool) -> list[int]:
    times: list[int] = []
    t = start_sec
    while t <= end_sec:
        times.append(t)
        t += lrt_headway_sec(preset_name, t, weekday=weekday)
    return times


def generate_lrt_rows(
    preset_name: str,
    *,
    start_sec: int = DEFAULT_START_SEC,
    end_sec: int = DEFAULT_END_SEC,
    dwell_sec: int = DEFAULT_DWELL_SEC,
    car_count: int | None = None,
    car_length_m: float | None = None,
) -> list[dict[str, Any]]:
    """Generate full-day LRT timetable rows for weekday (mask=31) and weekend (mask=96)."""
    if preset_name not in LRT_PRESETS:
        raise ValueError(f"Unknown LRT preset: {preset_name!r}")
    preset = LRT_PRESETS[preset_name]
    seg_runs_fwd = LRT_SEGMENT_RUN_SEC[preset_name]
    stations = preset.stations
    if len(seg_runs_fwd) != len(stations) - 1:
        raise ValueError(f"Segment run-time length mismatch for {preset_name}")

    eff_cars = car_count if car_count is not None else preset.car_count
    eff_len = car_length_m if car_length_m is not None else preset.car_length_m
    short = preset.short_name
    rows: list[dict[str, Any]] = []

    for tag, service_mask, is_weekday in (("W", 31, True), ("H", 96, False)):
        departures = _departure_times(preset_name, start_sec, end_sec, weekday=is_weekday)
        for direction_id in (0, 1):
            ordered_stations = stations if direction_id == 0 else tuple(reversed(stations))
            seg_runs = seg_runs_fwd if direction_id == 0 else tuple(reversed(seg_runs_fwd))
            headsign = preset.dir0_headsign if direction_id == 0 else preset.dir1_headsign
            phase_offset = 0 if direction_id == 0 else 180

            for idx, base_dep in enumerate(departures, start=1):
                dep0 = base_dep + phase_offset
                if dep0 > end_sec:
                    continue
                train_no = f"{short}-{tag}{direction_id}-{idx:03d}"
                cur = dep0
                n_stops = len(ordered_stations)
                for seq, st in enumerate(ordered_stations):
                    if seq == 0:
                        arr_sec = cur
                        dep_sec = cur
                    elif seq == n_stops - 1:
                        cur += seg_runs[seq - 1]
                        arr_sec = cur
                        dep_sec = cur
                    else:
                        cur += seg_runs[seq - 1]
                        arr_sec = cur
                        cur += dwell_sec
                        dep_sec = cur

                    rows.append(
                        {
                            "train_number": train_no,
                            "headsign": headsign,
                            "direction_id": direction_id,
                            "service_mask": service_mask,
                            "stop_id": st.code,
                            "arrival_hhmmss": format_hhmmss(arr_sec),
                            "departure_hhmmss": format_hhmmss(dep_sec),
                            "car_count": eff_cars,
                            "car_length_m": eff_len,
                        }
                    )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate full-day LRT operational timetables.")
    parser.add_argument(
        "--preset",
        choices=[*sorted(LRT_PRESETS), "all"],
        default="all",
        help="LRT preset to generate (default: all)",
    )
    parser.add_argument("--output-root", type=Path, default=Path("data/real"))
    parser.add_argument("--dwell-sec", type=int, default=DEFAULT_DWELL_SEC)
    parser.add_argument("--no-fallback-geom", action="store_true")
    args = parser.parse_args()

    targets = sorted(LRT_PRESETS) if args.preset == "all" else [args.preset]
    for name in targets:
        out_dir = args.output_root / name
        rows = generate_lrt_rows(name, dwell_sec=args.dwell_sec)
        out_csv = out_dir / "timetable.csv"
        write_timetable_csv(rows, out_csv)
        if not args.no_fallback_geom:
            write_fallback_geometry(LRT_PRESETS[name], out_dir)
        print(f"Wrote {len(rows)} rows for {name} -> {out_csv}")


if __name__ == "__main__":
    main()
