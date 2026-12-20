"""Parse flexible KRL schedule exports (JSON or CSV, long or wide station-matrix) into timetable.csv.

Supports:
- JSON list of train objects (`stops: [{station_name|station|stop_id, time_wib|arrival_wib|...}]`)
  or flat JSON list of stop-call rows (`{train_number, origin, destination, station_name, time_wib}`)
- Long CSV (`train_number, origin, destination, station_name, time_wib, ...`)
- Wide station-matrix CSV where rows are stations (`station_name` / `stasiun`) and columns are
  KA numbers (`1192`, `1507`, ...), or rows are `train_number` and columns are station names/codes.

Features:
- Normalizes station aliases (`DP`/`Depok`, `DPB`/`Depok Baru`, `MRI`/`Manggarai`, `JAKK`/`Jakarta Kota`,
  `NMO`/`Nambo`, `CBN`/`Cibinong`, `PDRG`/`Pondok Rajeg`).
- Deduplicates `train_number` so output never contains duplicate KA numbers.
- Handles midnight rollover (`00:15` after `23:50` -> `24:15:00`).
- Auto-fills `arrival_hhmmss` & `departure_hhmmss` (`dwell=30s`, `60s` at Manggarai, `0s` at terminal).
- Validates strictly monotonic non-decreasing times along consecutive stations.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

from scripts.jabodetabek_catalog import (
    KRL_BOGOR,
    PRESETS,
    RailPreset,
    StationSpec,
    format_hhmmss,
    normalize_key,
    resolve_station,
    write_fallback_geometry,
    write_timetable_csv,
)

TIME_WIB_RE = re.compile(r"^(\d{1,2}):([0-5]\d)(?::([0-5]\d))?$")
STATION_COL_KEYS = {"station_name", "station", "stasiun", "nama_stasiun", "stop_id", "stop_name"}
NAMBO_ORDER = {"NMO": 0.5, "CBN": 1.5, "PDRG": 2.5}


def parse_wib_clock_sec(value: str) -> int:
    text = str(value).strip().upper().replace("WIB", "").strip()
    match = TIME_WIB_RE.match(text)
    if not match:
        raise ValueError(f"Invalid WIB time string: {value!r}")
    hh = int(match.group(1))
    mm = int(match.group(2))
    ss = int(match.group(3) or 0)
    return hh * 3600 + mm * 60 + ss


def _station_order(preset: RailPreset, code: str) -> float:
    try:
        return float(preset.index_of(code))
    except KeyError:
        if preset.preset == "krl-bogor" and code in NAMBO_ORDER:
            return NAMBO_ORDER[code]
        raise


def _infer_direction(
    preset: RailPreset,
    origin: str | None,
    destination: str | None,
    ordered_specs: list[StationSpec],
) -> tuple[int, str]:
    if origin and destination:
        o_idx = _station_order(preset, resolve_station(preset, origin).code)
        d_idx = _station_order(preset, resolve_station(preset, destination).code)
        if o_idx < d_idx:
            return 0, resolve_station(preset, destination).name
        if o_idx > d_idx:
            return 1, resolve_station(preset, destination).name
    if len(ordered_specs) >= 2:
        first_idx = _station_order(preset, ordered_specs[0].code)
        last_idx = _station_order(preset, ordered_specs[-1].code)
        if first_idx < last_idx:
            return 0, ordered_specs[-1].name
        if first_idx > last_idx:
            return 1, ordered_specs[-1].name
    raise ValueError("Cannot infer direction_id from identical origin/destination stations")


def _is_blank_cell(val: Any) -> bool:
    s = str(val or "").strip()
    return s in ("", "-", "—", "–", "LS", "ls", "x", "X", "N/A", "null", "None")


def _parse_station_matrix_rows(
    rows: list[dict[str, str]],
    *,
    preset: RailPreset,
) -> list[dict[str, Any]]:
    """Parse wide station-matrix CSV where first col is station name & other cols are KA numbers."""
    if not rows:
        return []
    headers = list(rows[0].keys())
    station_col = next((h for h in headers if normalize_key(h) in {normalize_key(k) for k in STATION_COL_KEYS}), None)
    if station_col is None:
        return []

    meta_cols = {station_col}
    train_cols = [h for h in headers if h not in meta_cols and h.strip()]
    trains: list[dict[str, Any]] = []

    for tcol in train_cols:
        tno = re.sub(r"^(KA|ka)\s+", "", tcol.strip())
        stops: list[dict[str, str]] = []
        for r in rows:
            st_name = (r.get(station_col) or "").strip()
            cell = r.get(tcol)
            if not st_name or _is_blank_cell(cell):
                continue
            stops.append({"station_name": st_name, "time_wib": str(cell).strip()})
        if len(stops) >= 2:
            trains.append(
                {
                    "train_number": tno,
                    "car_count": preset.car_count,
                    "car_length_m": preset.car_length_m,
                    "stops": stops,
                }
            )
    return trains


def _extract_train_groups(payload: Any, *, preset: RailPreset = KRL_BOGOR) -> list[dict[str, Any]]:
    """Normalize JSON/CSV (nested, flat, or wide station-matrix) into a list of train dicts."""
    if isinstance(payload, dict) and "trains" in payload:
        payload = payload["trains"]
    if not isinstance(payload, list):
        raise ValueError("JSON KRL input must be a list or {\"trains\": [...]}")
    if not payload:
        return []

    if isinstance(payload[0], dict) and isinstance(payload[0].get("stops"), list):
        return payload

    if isinstance(payload[0], dict) and "train_number" not in payload[0]:
        matrix = _parse_station_matrix_rows(payload, preset=preset)
        if matrix:
            return matrix

    # Flat list of stop-call rows
    grouped: dict[str, dict[str, Any]] = {}
    for row in payload:
        tno = str(row["train_number"]).strip()
        grp = grouped.setdefault(
            tno,
            {
                "train_number": tno,
                "origin": row.get("origin"),
                "destination": row.get("destination"),
                "direction_id": row.get("direction_id"),
                "service_mask": row.get("service_mask", 127),
                "car_count": row.get("car_count", preset.car_count),
                "car_length_m": row.get("car_length_m", preset.car_length_m),
                "stops": [],
            },
        )
        grp["stops"].append(row)
    return list(grouped.values())


def load_krl_source(path: Path, *, preset: RailPreset = KRL_BOGOR) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".json":
        return _extract_train_groups(json.loads(path.read_text(encoding="utf-8")), preset=preset)
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return _extract_train_groups(rows, preset=preset)


def convert_krl_trains(
    trains: list[dict[str, Any]],
    *,
    preset: RailPreset = KRL_BOGOR,
    default_dwell_sec: int = 30,
    manggarai_dwell_sec: int = 60,
) -> list[dict[str, Any]]:
    """Normalize station aliases, deduplicate KA numbers, handle midnight rollover & dwell times."""
    out_rows: list[dict[str, Any]] = []
    seen_train_numbers: set[str] = set()

    for train in trains:
        train_no = str(train["train_number"]).strip()
        if train_no in seen_train_numbers:
            continue
        seen_train_numbers.add(train_no)

        raw_stops = train.get("stops") or []
        if len(raw_stops) < 2:
            raise ValueError(f"Train {train_no} must contain at least 2 stops")

        specs = [
            resolve_station(
                preset,
                str(s.get("station_name") or s.get("station") or s.get("stop_id") or ""),
            )
            for s in raw_stops
        ]

        if train.get("direction_id") is not None and str(train["direction_id"]).strip() != "":
            direction_id = int(train["direction_id"])
            headsign = str(
                train.get("destination")
                or train.get("headsign")
                or specs[-1].name
            ).strip()
            if headsign:
                try:
                    headsign = resolve_station(preset, headsign).name
                except ValueError:
                    pass
        else:
            direction_id, headsign = _infer_direction(
                preset,
                train.get("origin"),
                train.get("destination") or train.get("headsign"),
                specs,
            )

        service_mask = int(train.get("service_mask") or 127)
        car_count = int(train.get("car_count") or preset.car_count)
        car_length_m = float(train.get("car_length_m") or preset.car_length_m)

        prev_dep = -1
        n_stops = len(raw_stops)
        rollover_day_sec = 0

        for idx, (raw_s, spec) in enumerate(zip(raw_stops, specs)):
            arr_raw = raw_s.get("arrival_wib") or raw_s.get("arrival_hhmmss") or raw_s.get("time_wib")
            dep_raw = raw_s.get("departure_wib") or raw_s.get("departure_hhmmss")
            if not arr_raw:
                raise ValueError(f"Missing time_wib/arrival_wib for KA {train_no} at {spec.name}")

            arr_sec = parse_wib_clock_sec(str(arr_raw)) + rollover_day_sec
            # Handle midnight rollover (e.g. 23:50 -> 00:15 becomes 24:15:00)
            if prev_dep >= 18 * 3600 and arr_sec < prev_dep and (arr_sec + 86400 - prev_dep) <= 6 * 3600:
                rollover_day_sec += 86400
                arr_sec += 86400

            if arr_sec < prev_dep:
                raise ValueError(
                    f"Non-monotonic schedule for KA {train_no} at {spec.name}: "
                    f"{format_hhmmss(arr_sec)} < previous {format_hhmmss(prev_dep)}"
                )

            if dep_raw:
                dep_sec = parse_wib_clock_sec(str(dep_raw)) + rollover_day_sec
                if dep_sec < arr_sec and (dep_sec + 86400 - arr_sec) <= 6 * 3600:
                    rollover_day_sec += 86400
                    dep_sec += 86400
                if dep_sec < arr_sec:
                    raise ValueError(
                        f"Departure before arrival for KA {train_no} at {spec.name}"
                    )
            else:
                if idx == 0 or idx == n_stops - 1:
                    dep_sec = arr_sec
                else:
                    dwell = manggarai_dwell_sec if spec.code == "MRI" else default_dwell_sec
                    dep_sec = arr_sec + dwell

            prev_dep = dep_sec
            out_rows.append(
                {
                    "train_number": train_no,
                    "headsign": headsign,
                    "direction_id": direction_id,
                    "service_mask": service_mask,
                    "stop_id": spec.code,
                    "arrival_hhmmss": format_hhmmss(arr_sec),
                    "departure_hhmmss": format_hhmmss(dep_sec),
                    "car_count": car_count,
                    "car_length_m": car_length_m,
                }
            )

    return out_rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert KRL schedule JSON/CSV to JDTrack timetable.csv.")
    parser.add_argument("--input", type=Path, required=True, help="Input JSON or CSV KRL schedule")
    parser.add_argument(
        "--preset",
        choices=[k for k in sorted(PRESETS) if k.startswith("krl-")],
        default="krl-bogor",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--dwell-sec", type=int, default=30)
    parser.add_argument("--manggarai-dwell-sec", type=int, default=60)
    parser.add_argument("--no-fallback-geom", action="store_true")
    args = parser.parse_args()

    preset = PRESETS[args.preset]
    out_dir = args.output_dir or Path("data/real") / preset.preset
    trains = load_krl_source(args.input, preset=preset)
    rows = convert_krl_trains(
        trains,
        preset=preset,
        default_dwell_sec=args.dwell_sec,
        manggarai_dwell_sec=args.manggarai_dwell_sec,
    )
    out_csv = out_dir / "timetable.csv"
    write_timetable_csv(rows, out_csv)
    if not args.no_fallback_geom:
        write_fallback_geometry(preset, out_dir)
    unique_ka = len({r["train_number"] for r in rows})
    print(f"Converted {unique_ka} unique KRL trains ({len(rows)} rows) -> {out_csv}")


if __name__ == "__main__":
    main()
