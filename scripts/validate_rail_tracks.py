"""Automated geometry & station-snap validator for stitched rail tracks.

Detects:
- Inter-vertex jumps > max_jump_m (default 500 m)
- Station snap distances > max_snap_m (default 100 m)
- Non-monotonic stop_dist_m along the track (or backward jumps)
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.geometry import Coord, build_cumulative_distances, haversine_m, locate_stop


@dataclass(frozen=True)
class TrackJump:
    index: int
    distance_m: float
    start: Coord
    end: Coord


@dataclass(frozen=True)
class StationCheck:
    stop_id: str
    name: str
    stop_dist_m: float
    snap_m: float


@dataclass(frozen=True)
class TrackValidationReport:
    directory: Path
    ok: bool
    vertex_count: int
    total_km: float
    jumps: tuple[TrackJump, ...]
    bad_snaps: tuple[StationCheck, ...]
    non_monotonic: tuple[str, ...]
    stations: tuple[StationCheck, ...]


def _read_linestring(path: Path) -> list[Coord]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    geo_type = payload.get("type") if isinstance(payload, dict) else None
    if geo_type == "FeatureCollection":
        geom = payload["features"][0]["geometry"]
    elif geo_type == "Feature":
        geom = payload["geometry"]
    else:
        geom = payload
    coords = [(float(pt[0]), float(pt[1])) for pt in geom.get("coordinates", []) if len(pt) >= 2]
    if len(coords) < 2:
        raise ValueError(f"Track {path} must contain at least 2 coordinates")
    return coords


def validate_rail_dir(
    directory: Path,
    *,
    max_jump_m: float = 500.0,
    max_snap_m: float = 100.0,
) -> TrackValidationReport:
    """Validate `track_dir0.geojson` (or `track.geojson`) and `stops.csv` in `directory`."""
    track_path = directory / "track_dir0.geojson"
    if not track_path.is_file():
        track_path = directory / "track.geojson"
    if not track_path.is_file():
        raise FileNotFoundError(f"Missing track_dir0.geojson / track.geojson in {directory}")

    stops_path = directory / "stops.csv"
    if not stops_path.is_file():
        raise FileNotFoundError(f"Missing stops.csv in {directory}")

    coords = _read_linestring(track_path)
    cum = build_cumulative_distances(coords)

    jumps: list[TrackJump] = []
    for i in range(1, len(coords)):
        seg_d = cum[i] - cum[i - 1]
        if seg_d > max_jump_m:
            jumps.append(TrackJump(i, seg_d, coords[i - 1], coords[i]))

    stations: list[StationCheck] = []
    bad_snaps: list[StationCheck] = []
    non_monotonic: list[str] = []

    with stops_path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))

    # This report covers the main track. The importer checks branch shapes
    # against their own ordered trip calls, including shared stations.
    meta = directory / "route.json"
    branches = json.loads(meta.read_bytes()).get("branch_stops", {}) if meta.is_file() else {}
    branch_only = {sid for ids in branches.values() for sid in ids}
    prev_dist = -1.0
    prev_name = ""
    for row in rows:
        sid = (row.get("stop_id") or "").strip()
        if sid in branch_only:
            continue
        name = (row.get("name") or sid).strip()
        lon = float(row["lon"])
        lat = float(row["lat"])

        stop_dist_m = locate_stop(coords, cum, (lon, lat))
        nearest_m = min(haversine_m((lon, lat), c) for c in coords)
        check = StationCheck(sid, name, stop_dist_m, nearest_m)
        stations.append(check)

        if nearest_m > max_snap_m:
            bad_snaps.append(check)
        if stop_dist_m + 1e-3 < prev_dist:
            non_monotonic.append(
                f"{name} ({stop_dist_m:.1f} m) < previous {prev_name} ({prev_dist:.1f} m)"
            )
        prev_dist = max(prev_dist, stop_dist_m)
        prev_name = name

    ok = not jumps and not bad_snaps and not non_monotonic
    return TrackValidationReport(
        directory=directory,
        ok=ok,
        vertex_count=len(coords),
        total_km=cum[-1] / 1000.0,
        jumps=tuple(jumps),
        bad_snaps=tuple(bad_snaps),
        non_monotonic=tuple(non_monotonic),
        stations=tuple(stations),
    )


def format_report(report: TrackValidationReport) -> str:
    status = "OK" if report.ok else "FAIL"
    lines = [
        f"[{status}] {report.directory}: {report.vertex_count} vertices, {report.total_km:.2f} km, "
        f"{len(report.stations)} stations | jumps={len(report.jumps)} "
        f"bad_snaps={len(report.bad_snaps)} non_monotonic={len(report.non_monotonic)}"
    ]
    for j in report.jumps:
        lines.append(f"  JUMP idx={j.index}: {j.distance_m:.1f} m ({j.start} -> {j.end})")
    for s in report.bad_snaps:
        lines.append(f"  BAD_SNAP {s.name} ({s.stop_id}): snap={s.snap_m:.1f} m")
    for err in report.non_monotonic:
        lines.append(f"  NON_MONOTONIC {err}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate stitched OSM rail tracks and station snaps.")
    parser.add_argument("dirs", nargs="*", type=Path, help="Rail directories to validate (default: all under data/real)")
    parser.add_argument("--max-jump-m", type=float, default=500.0)
    parser.add_argument("--max-snap-m", type=float, default=100.0)
    args = parser.parse_args()

    targets = list(args.dirs)
    if not targets:
        root = Path("data/real")
        if root.is_dir():
            targets = sorted(
                p for p in root.iterdir()
                if p.is_dir() and ((p / "track_dir0.geojson").is_file() or (p / "track.geojson").is_file())
            )
    if not targets:
        print("No rail track directories found to validate.", file=sys.stderr)
        sys.exit(1)

    all_ok = True
    for d in targets:
        report = validate_rail_dir(d, max_jump_m=args.max_jump_m, max_snap_m=args.max_snap_m)
        print(format_report(report))
        if not report.ok:
            all_ok = False

    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
