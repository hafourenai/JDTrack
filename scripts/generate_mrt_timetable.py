"""Generate realistic full-day MRT Jakarta (Lebak Bulus Grab – Bundaran HI Bank DKI) timetable.

Produces `data/real/mrt-ns/timetable.csv` (and fallback track/stops if OSM files aren't present yet)
with weekday (service_mask=31) peak 5-min / off-peak 10-min headways and weekend (service_mask=96)
10-min headways across all 13 stations (~30 min end-to-end).
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from scripts.jabodetabek_catalog import (
    MRT_NS,
    format_hhmmss,
    write_fallback_geometry,
    write_timetable_csv,
)

# Realistic inter-station running times in seconds between the 13 consecutive MRT_NS stations.
# Sum of run times (1440s = 24 min) + 11 * 30s intermediate dwell (330s) = 1770s (~29.5 min).
MRT_SEGMENT_RUN_SEC: tuple[int, ...] = (
    150,  # LBB -> FTM (Fatmawati Indomaret)
    120,  # FTM -> CPR (Cipete Raya)
    105,  # CPR -> HJN (Haji Nawi)
    105,  # HJN -> BLA (Blok A)
    115,  # BLA -> BLM (Blok M BCA)
    95,   # BLM -> ASN (ASEAN)
    120,  # ASN -> SNY (Senayan Mastercard)
    100,  # SNY -> IST (Istora Mandiri)
    125,  # IST -> BNH (Bendungan Hilir)
    100,  # BNH -> STB (Setiabudi Astra)
    130,  # STB -> DKA (Dukuh Atas BNI)
    175,  # DKA -> BHI (Bundaran HI Bank DKI)
)

DEFAULT_START_SEC = 5 * 3600           # 05:00:00 WIB
DEFAULT_END_SEC = 23 * 3600 + 30 * 60  # 23:30:00 WIB
DEFAULT_DWELL_SEC = 30


def weekday_headway_sec(dep_sec: int) -> int:
    """5 min during weekday peak (07:00-09:00 & 17:00-19:00 WIB), 10 min otherwise."""
    if (7 * 3600 <= dep_sec < 9 * 3600) or (17 * 3600 <= dep_sec < 19 * 3600):
        return 300
    return 600


def _departure_times(start_sec: int, end_sec: int, *, weekday: bool) -> list[int]:
    times: list[int] = []
    t = start_sec
    while t <= end_sec:
        times.append(t)
        t += weekday_headway_sec(t) if weekday else 600
    return times


def generate_mrt_rows(
    *,
    start_sec: int = DEFAULT_START_SEC,
    end_sec: int = DEFAULT_END_SEC,
    dwell_sec: int = DEFAULT_DWELL_SEC,
    car_count: int = MRT_NS.car_count,
    car_length_m: float = MRT_NS.car_length_m,
) -> list[dict[str, Any]]:
    """Generate timetable rows for weekday (mask=31) and weekend (mask=96), both directions."""
    stations = MRT_NS.stations
    if len(MRT_SEGMENT_RUN_SEC) != len(stations) - 1:
        raise ValueError("MRT_SEGMENT_RUN_SEC length mismatch")

    rows: list[dict[str, Any]] = []
    schedules = (
        ("W", 31, True),   # Mon-Fri (bits 0..4)
        ("H", 96, False),  # Sat-Sun (bits 5..6)
    )

    for tag, service_mask, is_weekday in schedules:
        departures = _departure_times(start_sec, end_sec, weekday=is_weekday)
        for direction_id in (0, 1):
            ordered_stations = stations if direction_id == 0 else tuple(reversed(stations))
            seg_runs = (
                MRT_SEGMENT_RUN_SEC
                if direction_id == 0
                else tuple(reversed(MRT_SEGMENT_RUN_SEC))
            )
            headsign = MRT_NS.dir0_headsign if direction_id == 0 else MRT_NS.dir1_headsign
            phase_offset = 0 if direction_id == 0 else 150  # 2.5 min stagger for realistic crossings

            for idx, base_dep in enumerate(departures, start=1):
                dep0 = base_dep + phase_offset
                if dep0 > end_sec:
                    continue
                train_no = f"MRT-{tag}{direction_id}-{idx:03d}"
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
                            "car_count": car_count,
                            "car_length_m": car_length_m,
                        }
                    )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate full-day MRT Jakarta timetable.")
    parser.add_argument("--output-dir", type=Path, default=Path("data/real/mrt-ns"))
    parser.add_argument("--dwell-sec", type=int, default=DEFAULT_DWELL_SEC)
    parser.add_argument("--car-count", type=int, default=MRT_NS.car_count)
    parser.add_argument("--car-length-m", type=float, default=MRT_NS.car_length_m)
    parser.add_argument("--no-fallback-geom", action="store_true")
    args = parser.parse_args()

    rows = generate_mrt_rows(
        dwell_sec=args.dwell_sec,
        car_count=args.car_count,
        car_length_m=args.car_length_m,
    )
    out_csv = args.output_dir / "timetable.csv"
    write_timetable_csv(rows, out_csv)
    if not args.no_fallback_geom:
        write_fallback_geometry(MRT_NS, args.output_dir)
    print(f"Wrote {len(rows)} MRT timetable rows -> {out_csv}")


if __name__ == "__main__":
    main()
