"""Generate realistic full-day baseline operational timetables for 4 KRL Jabodetabek lines.

Uses actual `stop_dist_m` projected along the stitched OSM tracks in `data/real/<preset>/`
with realistic KRL cruise speed (~45 km/h) and station dwell times (30s regular, 60s major hubs).
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.geometry import build_cumulative_distances, locate_stop
from scripts.import_timetable import branch_tracks, load_tracks_from_dir
from scripts.jabodetabek_catalog import (
    EXTRA_STATION_ALIASES,
    KRL_BOGOR,
    KRL_CIKARANG,
    KRL_RANGKASBITUNG,
    KRL_TANGERANG,
    RailPreset,
    StationSpec,
    format_hhmmss,
    write_fallback_geometry,
    write_timetable_csv,
)

DEFAULT_START_SEC = 4 * 3600 + 30 * 60   # 04:30:00 WIB
DEFAULT_END_SEC = 23 * 3600 + 30 * 60    # 23:30:00 WIB
DEFAULT_CAR_COUNT = 8
DEFAULT_CAR_LENGTH_M = 20.0
MAJOR_HUB_CODES = {"MRI", "THB", "DU", "JNG", "KPB"}
CRUISE_SPEED_MPS = 12.6  # ~45.4 km/h
ACCEL_BRAKE_PENALTY_SEC = 25.0

KRL_PRESETS: dict[str, RailPreset] = {
    "krl-bogor": KRL_BOGOR,
    "krl-cikarang": KRL_CIKARANG,
    "krl-rangkasbitung": KRL_RANGKASBITUNG,
    "krl-tangerang": KRL_TANGERANG,
}


@dataclass(frozen=True)
class ServicePattern:
    start_code: str
    end_code: str
    peak_only: bool
    peak_headway_sec: int
    offpeak_headway_sec: int
    weekend_headway_sec: int
    phase_offset_sec: int = 0


KRL_LINE_CONFIG: dict[str, dict[str, Any]] = {
    "krl-bogor": {
        "ka_base": 1000,
        "patterns": (
            ServicePattern("BOO", "JAKK", False, 600, 720, 900, 0),    # Bogor <-> Jakarta Kota
            ServicePattern("DP", "JAKK", True, 600, 0, 0, 300),        # Peak short-turn Depok <-> Jakarta Kota
        ),
    },
    "krl-cikarang": {
        "ka_base": 5000,
        "patterns": (
            ServicePattern("CKR", "KPB", False, 720, 900, 1080, 0),    # Cikarang <-> Kampung Bandan
            ServicePattern("BKS", "KPB", True, 720, 0, 0, 360),        # Peak short-turn Bekasi <-> Kampung Bandan
        ),
    },
    "krl-rangkasbitung": {
        "ka_base": 1600,
        "patterns": (
            ServicePattern("RK", "THB", False, 900, 1200, 1200, 0),    # Rangkasbitung <-> Tanah Abang
            ServicePattern("PRP", "THB", True, 600, 0, 0, 300),        # Peak short-turn Parung Panjang <-> Tanah Abang
            ServicePattern("SRP", "THB", True, 900, 0, 0, 450),        # Peak short-turn Serpong <-> Tanah Abang
        ),
    },
    "krl-tangerang": {
        "ka_base": 1900,
        "patterns": (
            ServicePattern("TNG", "DU", False, 600, 900, 900, 0),      # Tangerang <-> Duri
        ),
    },
}


def _is_peak(sec: int) -> bool:
    return (6 * 3600 <= sec < 9 * 3600 + 1800) or (16 * 3600 <= sec < 19 * 3600 + 1800)


def _compute_segment_durations(preset_name: str, data_dir: Path) -> tuple[list[StationSpec], list[int]]:
    preset = KRL_PRESETS[preset_name]
    dir_path = data_dir / preset_name
    stops_csv = dir_path / "stops.csv"
    if (dir_path / "track_dir0.geojson").is_file() and stops_csv.is_file():
        tracks = load_tracks_from_dir(dir_path)
        coords = tracks[0]
        cum = build_cumulative_distances(coords)
        lon_lat_by_code: dict[str, tuple[float, float]] = {}
        with stops_csv.open("r", encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                lon_lat_by_code[r["stop_id"].strip()] = (float(r["lon"]), float(r["lat"]))
        dists = [
            locate_stop(coords, cum, lon_lat_by_code.get(st.code, (st.lon, st.lat)))
            for st in preset.stations
        ]
    else:
        coords = [(st.lon, st.lat) for st in preset.stations]
        cum = build_cumulative_distances(coords)
        dists = cum

    return list(preset.stations), _segment_seconds(dists)


def _segment_seconds(dists: list[float]) -> list[int]:
    seg_secs: list[int] = []
    for a, b in zip(dists, dists[1:]):
        dist_m = max(300.0, b - a)
        raw_sec = dist_m / CRUISE_SPEED_MPS + ACCEL_BRAKE_PENALTY_SEC
        # Round to nearest 15s, minimum 90s between stations
        rounded = max(90, int(round(raw_sec / 15.0) * 15))
        seg_secs.append(rounded)
    return seg_secs


def _departures_for_pattern(
    pat: ServicePattern,
    start_sec: int,
    end_sec: int,
    *,
    weekday: bool,
) -> list[int]:
    deps: list[int] = []
    if not weekday:
        if pat.peak_only or pat.weekend_headway_sec <= 0:
            return deps
        t = start_sec + pat.phase_offset_sec
        while t <= end_sec:
            deps.append(t)
            t += pat.weekend_headway_sec
        return deps

    t = start_sec + pat.phase_offset_sec
    while t <= end_sec:
        if _is_peak(t):
            deps.append(t)
            t += pat.peak_headway_sec
        else:
            if not pat.peak_only and pat.offpeak_headway_sec > 0:
                deps.append(t)
            step = pat.offpeak_headway_sec if pat.offpeak_headway_sec > 0 else pat.peak_headway_sec
            t += step
    return deps


def generate_krl_rows(
    preset_name: str,
    *,
    data_dir: Path = Path("data/real"),
    start_sec: int = DEFAULT_START_SEC,
    end_sec: int = DEFAULT_END_SEC,
    car_count: int = DEFAULT_CAR_COUNT,
    car_length_m: float = DEFAULT_CAR_LENGTH_M,
) -> list[dict[str, Any]]:
    """Generate full-day KRL baseline timetable rows for weekday (mask=31) and weekend (mask=96)."""
    if preset_name not in KRL_PRESETS:
        raise ValueError(f"Unknown KRL preset: {preset_name!r}")
    preset = KRL_PRESETS[preset_name]
    cfg = KRL_LINE_CONFIG[preset_name]
    stations, seg_runs_fwd = _compute_segment_durations(preset_name, data_dir)
    code_to_idx = {st.code: i for i, st in enumerate(stations)}

    rows: list[dict[str, Any]] = []
    for is_weekday, service_mask in ((True, 31), (False, 96)):
        ka_even = cfg["ka_base"] + (0 if is_weekday else 200)
        ka_odd = cfg["ka_base"] + (1 if is_weekday else 201)

        for pat in cfg["patterns"]:
            i0 = code_to_idx[pat.start_code]
            i1 = code_to_idx[pat.end_code]
            deps = _departures_for_pattern(pat, start_sec, end_sec, weekday=is_weekday)

            for direction_id in (0, 1):
                if direction_id == 0:
                    st_slice = stations[i0 : i1 + 1]
                    seg_slice = seg_runs_fwd[i0:i1]
                    dir_shift = 0
                else:
                    st_slice = list(reversed(stations[i0 : i1 + 1]))
                    seg_slice = list(reversed(seg_runs_fwd[i0:i1]))
                    dir_shift = 180

                for dep_base in deps:
                    dep0 = dep_base + dir_shift
                    if dep0 > end_sec:
                        continue
                    if direction_id == 0:
                        train_no = str(ka_even)
                        ka_even += 2
                    else:
                        train_no = str(ka_odd)
                        ka_odd += 2

                    _append_trip(rows, st_slice, seg_slice, dep0, train_no, direction_id,
                                 service_mask, car_count, car_length_m)

    if preset_name == "krl-bogor":
        root = data_dir / preset_name
        pair = branch_tracks(root).get("NMO")
        if pair:
            # Daily estimated service, not official Gapeka. Run times use OSM
            # distances, cruise speed, braking allowance and the same hub dwell.
            with (root / "stops.csv").open(encoding="utf-8-sig") as f:
                points = {r["stop_id"]: (float(r["lon"]), float(r["lat"])) for r in csv.DictReader(f)}
            spur = [EXTRA_STATION_ALIASES[k] for k in ("NMO", "CBN", "PDRG")]
            through = spur + stations[code_to_idx["CTA"]:]
            for direction, coords in pair.items():
                calls = through[::-1] if direction else through
                cum = build_cumulative_distances(coords)
                runs = _segment_seconds([locate_stop(coords, cum, points[st.code]) for st in calls])
                # 90 min headways. Stagger entry into the shared single track by 45 min.
                trunk = sum(runs[:-3]) + sum(_dwell(st) for st in calls[1:-3]) if direction else 0
                phase = (45 * 60 - trunk) % 5400 if direction else 0
                for i, dep in enumerate(range(start_sec + phase, end_sec + 1, 5400)[:12]):
                    _append_trip(rows, calls, runs, dep, f"NMO-{2*i+direction+1:02d}",
                                 direction, 127, car_count, car_length_m)
    return rows


def _dwell(st: StationSpec) -> int:
    return 60 if st.code in MAJOR_HUB_CODES else 30


def _append_trip(rows: list[dict[str, Any]], st_slice: list[StationSpec], seg_slice: list[int],
                 dep0: int, train_no: str, direction_id: int, service_mask: int,
                 car_count: int, car_length_m: float) -> None:
    n_stops = len(st_slice)
    headsign = st_slice[-1].name
    cur = dep0
    for seq, st in enumerate(st_slice):
        if seq == 0:
            arr_sec = cur
            dep_sec = cur
        elif seq == n_stops - 1:
            cur += seg_slice[seq - 1]
            arr_sec = cur
            dep_sec = cur
        else:
            cur += seg_slice[seq - 1]
            arr_sec = cur
            dwell = _dwell(st)
            cur += dwell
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate full-day KRL baseline timetables.")
    parser.add_argument("--preset", choices=[*sorted(KRL_PRESETS), "all"], default="all")
    parser.add_argument("--output-root", type=Path, default=Path("data/real"))
    parser.add_argument("--car-count", type=int, default=DEFAULT_CAR_COUNT)
    parser.add_argument("--car-length-m", type=float, default=DEFAULT_CAR_LENGTH_M)
    parser.add_argument("--no-fallback-geom", action="store_true")
    args = parser.parse_args()

    targets = sorted(KRL_PRESETS) if args.preset == "all" else [args.preset]
    for name in targets:
        out_dir = args.output_root / name
        if not args.no_fallback_geom:
            write_fallback_geometry(KRL_PRESETS[name], out_dir)
        rows = generate_krl_rows(
            name,
            data_dir=args.output_root,
            car_count=args.car_count,
            car_length_m=args.car_length_m,
        )
        out_csv = out_dir / "timetable.csv"
        write_timetable_csv(rows, out_csv)
        trips_cnt = len({(r["train_number"], r["service_mask"]) for r in rows})
        print(f"Wrote {trips_cnt} trips ({len(rows)} rows) for {name} -> {out_csv}")


if __name__ == "__main__":
    main()
