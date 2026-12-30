"""Import a real timetable (track.geojson + stops.csv + timetable.csv) into PostGIS / snapshots."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
from pathlib import Path
from typing import Any

from backend.geometry import Coord, haversine_m, build_cumulative_distances, locate_stop, offset_polyline_m
from backend.schedule import route_metadata
from scripts.build_static_transit import write_snapshots

TIME_RE = re.compile(r"^(\d+):([0-5]\d):([0-5]\d)$")


def parse_hhmmss(value: str) -> int:
    """Parse HH:MM:SS (allowing HH >= 24 for post-midnight service) to seconds."""
    text = value.strip()
    match = TIME_RE.match(text)
    if not match:
        raise ValueError(f"Invalid HH:MM:SS timestamp: {value!r}")
    hours, minutes, seconds = (int(g) for g in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _extract_linestring_coords(geom: dict[str, Any]) -> list[Coord]:
    if geom.get("type") != "LineString":
        raise ValueError(f"Expected LineString geometry, got {geom.get('type')!r}")
    raw = geom.get("coordinates") or []
    coords = [(float(pt[0]), float(pt[1])) for pt in raw if isinstance(pt, (list, tuple)) and len(pt) >= 2]
    if len(coords) < 2:
        raise ValueError("LineString must contain at least 2 coordinates")
    return coords


def load_track_geojson(path: Path, parallel_offset_m: float = 2.5) -> dict[int, list[Coord]]:
    """Load directional track polylines from GeoJSON LineString/Feature/FeatureCollection."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid GeoJSON object in {path}")

    tracks: dict[int, list[Coord]] = {}
    geo_type = payload.get("type")

    if geo_type == "FeatureCollection":
        features = payload.get("features") or []
        for feat in features:
            if not isinstance(feat, dict):
                continue
            geom = feat.get("geometry") or {}
            if geom.get("type") != "LineString":
                continue
            props = feat.get("properties") or {}
            coords = _extract_linestring_coords(geom)
            if "direction_id" in props and props["direction_id"] is not None:
                tracks[int(props["direction_id"])] = coords
            elif 0 not in tracks:
                tracks[0] = coords
    elif geo_type == "Feature":
        props = payload.get("properties") or {}
        dir_id = int(props.get("direction_id", 0))
        tracks[dir_id] = _extract_linestring_coords(payload.get("geometry") or {})
    elif geo_type == "LineString":
        tracks[0] = _extract_linestring_coords(payload)
    else:
        raise ValueError(f"Unsupported GeoJSON type: {geo_type!r}")

    if not tracks:
        raise ValueError(f"No LineString geometry found in {path}")

    # Synthesize opposite direction polyline with parallel track offset when only 1 direction supplied
    if 0 in tracks and 1 not in tracks:
        base = tracks[0]
        if parallel_offset_m > 0:
            tracks[0] = offset_polyline_m(base, parallel_offset_m)
            tracks[1] = offset_polyline_m(list(reversed(base)), parallel_offset_m)
        else:
            tracks[1] = list(reversed(base))
    elif 1 in tracks and 0 not in tracks:
        base = tracks[1]
        if parallel_offset_m > 0:
            tracks[1] = offset_polyline_m(base, parallel_offset_m)
            tracks[0] = offset_polyline_m(list(reversed(base)), parallel_offset_m)
        else:
            tracks[0] = list(reversed(base))

    return tracks


def _read_single_linestring(path: Path) -> list[Coord]:
    """Read exactly one LineString (first one) from a GeoJSON file, without any offsetting."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    geo_type = payload.get("type") if isinstance(payload, dict) else None
    if geo_type == "FeatureCollection":
        for feat in payload.get("features") or []:
            geom = (feat or {}).get("geometry") or {}
            if geom.get("type") == "LineString":
                return _extract_linestring_coords(geom)
        raise ValueError(f"No LineString feature in {path}")
    if geo_type == "Feature":
        return _extract_linestring_coords(payload.get("geometry") or {})
    if geo_type == "LineString":
        return _extract_linestring_coords(payload)
    raise ValueError(f"Unsupported GeoJSON in {path}")


def load_tracks_from_dir(directory: Path, parallel_offset_m: float = 2.25) -> dict[int, list[Coord]]:
    """Load `track_dir0.geojson` + `track_dir1.geojson` (preferred) or a single `track.geojson`."""
    d0 = directory / "track_dir0.geojson"
    d1 = directory / "track_dir1.geojson"
    if d0.is_file() and d1.is_file():
        return {0: _read_single_linestring(d0), 1: _read_single_linestring(d1)}
    single = directory / "track.geojson"
    if single.is_file():
        return load_track_geojson(single, parallel_offset_m=parallel_offset_m)
    if d0.is_file():
        return load_track_geojson(d0, parallel_offset_m=parallel_offset_m)
    raise FileNotFoundError(f"No track_dir0/track_dir1.geojson or track.geojson in {directory}")


def branch_tracks(directory: Path) -> dict[str, dict[int, list[Coord]]]:
    """Map branch-only stop IDs to their pair of directional shapes."""
    meta = directory / "route.json"
    if not meta.is_file():
        return {}
    by_stop = {}
    for name, ids in json.loads(meta.read_bytes()).get("branch_stops", {}).items():
        if not re.fullmatch(r"[a-z0-9_-]+", name):
            raise ValueError(f"Invalid branch name {name}")
        pair = {d: _read_single_linestring(directory / f"track_{name}_dir{d}.geojson") for d in (0, 1)}
        for sid in ids:
            if sid in by_stop:
                raise ValueError(f"Ambiguous branch stop {sid}")
            by_stop[sid] = pair
    return by_stop


def build_timetable_dataset(
    track_path: Path | None,
    stops_path: Path,
    timetable_path: Path,
    *,
    tracks: dict[int, list[Coord]] | None = None,
    route_id: str = "KRL_BGR",
    short_name: str = "B",
    long_name: str = "KRL Lin Bogor",
    operator_code: str = "KCI",
    mode_category: str = "rail",
    color_hex: str = "#DC2626",
    car_length_m: float = 20.0,
    parallel_offset_m: float = 2.5,
) -> dict[str, Any]:
    """Build normalized transit snapshot dataset from track.geojson, stops.csv, and timetable.csv."""
    if mode_category not in ("rail", "brt", "mixed"):
        raise ValueError(f"mode_category must be rail/brt/mixed, got {mode_category!r}")
    norm_color = color_hex if color_hex.startswith("#") else f"#{color_hex}"
    traffic_weight = 0.0 if mode_category == "rail" else (0.45 if mode_category == "brt" else 0.85)

    if tracks is None:
        if track_path is None:
            raise ValueError("Either track_path or tracks must be provided")
        tracks = load_track_geojson(track_path, parallel_offset_m=parallel_offset_m)

    stops: list[dict[str, Any]] = []
    stops_by_id: dict[str, dict[str, Any]] = {}
    with stops_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            sid = (row.get("stop_id") or "").strip()
            if not sid:
                continue
            stop_obj = {
                "stop_id": sid,
                "name": (row.get("name") or sid).strip(),
                "lat": float(row["lat"]),
                "lon": float(row["lon"]),
                "default_dwell_s": int(row.get("default_dwell_s") or 20),
            }
            stops.append(stop_obj)
            stops_by_id[sid] = stop_obj

    if len(stops) < 2:
        raise ValueError("stops.csv must contain at least 2 stops")

    grouped: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
    with timetable_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for line_no, row in enumerate(reader, start=2):
            train_no = (row.get("train_number") or "").strip()
            if not train_no:
                raise ValueError(f"Missing train_number on timetable.csv line {line_no}")
            direction_id = int(row.get("direction_id") or 0)
            stop_id = (row.get("stop_id") or "").strip()
            if stop_id not in stops_by_id:
                raise ValueError(f"Unknown stop_id {stop_id!r} on line {line_no}")
            arr_sec = parse_hhmmss(row["arrival_hhmmss"])
            dep_sec = parse_hhmmss(row["departure_hhmmss"])
            if dep_sec < arr_sec:
                raise ValueError(
                    f"departure_hhmmss < arrival_hhmmss for KA {train_no} at {stop_id} (line {line_no})"
                )
            svc_mask = int(row.get("service_mask") or 127)
            grouped.setdefault((train_no, direction_id, svc_mask), []).append(
                {
                    "headsign": (row.get("headsign") or "").strip(),
                    "service_mask": svc_mask,
                    "stop_id": stop_id,
                    "arrival_sec": arr_sec,
                    "departure_sec": dep_sec,
                    "car_count": max(1, int(row.get("car_count") or (8 if mode_category == "rail" else 1))),
                    "car_length_m": float(row.get("car_length_m") or car_length_m),
                    "line_no": line_no,
                }
            )

    if not grouped:
        raise ValueError("timetable.csv contains no trip rows")

    meta_path = timetable_path.parent / "route.json"
    metadata = route_metadata(json.loads(meta_path.read_bytes()) if meta_path.is_file() else {})
    route = {
        **metadata,
        "route_id": route_id,
        "operator_code": operator_code,
        "short_name": short_name,
        "long_name": long_name,
        "mode_category": mode_category,
        "traffic_weight": traffic_weight,
        "color_hex": norm_color,
    }

    patterns: list[dict[str, Any]] = []
    branches = branch_tracks(stops_path.parent)
    pattern_by_sig: dict[tuple[int, tuple[str, ...]], dict[str, Any]] = {}
    trips: list[dict[str, Any]] = []
    stop_times: list[dict[str, Any]] = []

    for (train_no, direction_id, svc_mask), rows in grouped.items():
        if len(rows) < 2:
            raise ValueError(f"Train {train_no} (dir {direction_id}) must have at least 2 stops")
        if direction_id not in tracks:
            raise ValueError(f"No track geometry for direction_id={direction_id}")

        # Validate monotonic non-decreasing timestamps
        prev_dep = -1
        for r in rows:
            if r["arrival_sec"] < prev_dep:
                raise ValueError(
                    f"Non-monotonic timetable for KA {train_no} at {r['stop_id']} "
                    f"(line {r['line_no']}: arrival precedes previous departure)"
                )
            prev_dep = r["departure_sec"]

        stop_ids = tuple(r["stop_id"] for r in rows)
        sig = (direction_id, stop_ids)
        if sig not in pattern_by_sig:
            overrides = [branches[sid] for sid in stop_ids if sid in branches]
            if any(pair is not overrides[0] for pair in overrides):
                raise ValueError(f"Train {train_no} mixes branch shapes")
            coords = (overrides[0] if overrides else tracks)[direction_id]
            cum = build_cumulative_distances(coords)
            pat_stops: list[dict[str, Any]] = []
            prev_dist = -1.0
            for seq, sid in enumerate(stop_ids):
                s = stops_by_id[sid]
                dist_m = locate_stop(coords, cum, (s["lon"], s["lat"]))
                if overrides:
                    if min(haversine_m(c, (s["lon"], s["lat"])) for c in coords) > 100:
                        raise ValueError(f"Stop {sid} too far from branch vertices")
                    if dist_m <= prev_dist:
                        raise ValueError(f"Non-increasing branch projection at {sid} for train {train_no}")
                if dist_m + 1e-3 < prev_dist:
                    raise ValueError(
                        f"Stop {sid} projects backwards along direction {direction_id} track "
                        f"({dist_m:.1f}m < {prev_dist:.1f}m)"
                    )
                prev_dist = max(prev_dist, dist_m)
                pat_stops.append(
                    {
                        "stop_seq": seq,
                        "stop_id": sid,
                        "stop_dist_m": dist_m,
                        "dwell_sec": s["default_dwell_s"],
                    }
                )
            pid = f"{route_id}:imp:d{direction_id}:p{len(patterns)}"
            pat = {
                "pattern_id": pid,
                "route_id": route_id,
                "direction_id": direction_id,
                "coords": [[round(lon, 6), round(lat, 6)] for lon, lat in coords],
                "cum_dist_m": cum,
                "total_length_m": cum[-1],
                "stops": pat_stops,
            }
            patterns.append(pat)
            pattern_by_sig[sig] = pat

        pat = pattern_by_sig[sig]
        first_row = rows[0]
        last_row = rows[-1]
        mask_suffix = f":m{svc_mask}" if svc_mask != 127 else ""
        tid = f"{route_id}:KA{train_no}:d{direction_id}{mask_suffix}"
        headsign = first_row["headsign"] or stops_by_id[last_row["stop_id"]]["name"]
        trips.append(
            {
                "trip_id": tid,
                "route_id": route_id,
                "pattern_id": pat["pattern_id"],
                "service_mask": first_row["service_mask"],
                "start_sec": first_row["arrival_sec"],
                "end_sec": last_row["departure_sec"],
                "train_number": train_no,
                "headsign": headsign,
                "car_count": first_row["car_count"],
                "car_length_m": float(first_row["car_length_m"]),
            }
        )
        for seq, r in enumerate(rows):
            stop_times.append(
                {
                    "trip_id": tid,
                    "stop_seq": seq,
                    "arrival_sec": r["arrival_sec"],
                    "departure_sec": r["departure_sec"],
                }
            )

    return {
        "routes": [route],
        "stops": stops,
        "patterns": patterns,
        "trips": trips,
        "stop_times": stop_times,
        "corridors": [],
        "corridor_map": [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Import real KA timetable from GeoJSON + CSV.")
    parser.add_argument("--track", type=Path, required=True, help="Path to track.geojson")
    parser.add_argument("--stops", type=Path, required=True, help="Path to stops.csv")
    parser.add_argument("--timetable", type=Path, required=True, help="Path to timetable.csv")
    parser.add_argument("--route-id", default="KRL_BGR")
    parser.add_argument("--short-name", default="B")
    parser.add_argument("--long-name", default="Lin Bogor (Imported)")
    parser.add_argument("--operator-code", default="KCI")
    parser.add_argument("--mode-category", choices=("rail", "brt", "mixed"), default="rail")
    parser.add_argument("--color-hex", default="#DC2626")
    parser.add_argument("--car-length-m", type=float, default=20.0)
    parser.add_argument("--parallel-offset-m", type=float, default=2.5)
    parser.add_argument("--output", type=Path, default=Path("data/static"))
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    args = parser.parse_args()

    data = build_timetable_dataset(
        args.track,
        args.stops,
        args.timetable,
        route_id=args.route_id,
        short_name=args.short_name,
        long_name=args.long_name,
        operator_code=args.operator_code,
        mode_category=args.mode_category,
        color_hex=args.color_hex,
        car_length_m=args.car_length_m,
        parallel_offset_m=args.parallel_offset_m,
    )
    if args.database_url:
        from backend.database import import_data

        import_data(args.database_url, data)
    version = write_snapshots(data, args.output)
    print(
        f"Imported timetable snapshot {version}: {len(data['trips'])} trips, "
        f"{len(data['stops'])} stops -> {args.output}"
    )


if __name__ == "__main__":
    main()
