"""Unified multi-operator Jabodetabek builder (MRT + KRL + GTFS TransJakarta + 30 corridors).

Example:
    python -m scripts.build_jabodetabek \\
        --database-url postgresql://transit:transit@localhost:5433/transit \\
        --timetable-dir data/real/mrt-ns \\
        --timetable-dir data/real/krl-bogor \\
        --gtfs-zip data/real/transjakarta/gtfs.zip \\
        --corridors-preset jabodetabek-30 \\
        --clean
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from backend.corridors import build_jabodetabek_30_corridors
from backend.geometry import Coord
from scripts.build_static_transit import (
    locate_with_postgis,
    map_corridors,
    read_gtfs,
    write_snapshots,
)
from scripts.import_timetable import build_timetable_dataset, load_tracks_from_dir
from scripts.jabodetabek_catalog import PRESETS


CORRIDOR_PRESETS = {"jabodetabek-30": build_jabodetabek_30_corridors}


def _resolve_timetable_meta(tt_dir: Path) -> dict[str, Any]:
    route_file = tt_dir / "route.json"
    if route_file.is_file():
        return json.loads(route_file.read_text(encoding="utf-8"))
    for key, preset in PRESETS.items():
        if key in tt_dir.name.lower():
            return preset.route_meta()
    slug = tt_dir.name.upper().replace("-", "_")
    return {
        "namespace": slug.split("_")[0],
        "route_id": slug,
        "short_name": slug[:4],
        "long_name": tt_dir.name,
        "operator_code": slug.split("_")[0],
        "mode_category": "rail",
        "color_hex": "#DC2626",
        "car_length_m": 20.0,
    }


def _namespace_dataset(ds: dict[str, Any], prefix: str) -> dict[str, Any]:
    """Apply operator namespace prefix (`MRT:`, `KRL:`, `TJ:`) if not already prefixed."""
    def ns(val: str) -> str:
        return val if val.startswith(prefix) else f"{prefix}{val}"

    routes = [{**r, "route_id": ns(r["route_id"])} for r in ds["routes"]]
    stops = [{**s, "stop_id": ns(s["stop_id"])} for s in ds["stops"]]
    patterns = [
        {
            **p,
            "pattern_id": ns(p["pattern_id"]),
            "route_id": ns(p["route_id"]),
            "stops": [{**st, "stop_id": ns(st["stop_id"])} for st in p["stops"]],
        }
        for p in ds["patterns"]
    ]
    trips = [
        {
            **t,
            "trip_id": ns(t["trip_id"]),
            "route_id": ns(t["route_id"]),
            "pattern_id": ns(t["pattern_id"]),
        }
        for t in ds["trips"]
    ]
    stop_times = [{**st, "trip_id": ns(st["trip_id"])} for st in ds["stop_times"]]
    return dict(routes=routes, stops=stops, patterns=patterns, trips=trips, stop_times=stop_times)


def clean_database(database_url: str) -> None:
    import psycopg

    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        cur.execute(
            "TRUNCATE transit_stop_times, transit_trips, transit_pattern_stops, "
            "pattern_corridor_map, transit_patterns, transit_stops, transit_routes, "
            "traffic_corridors CASCADE"
        )


def map_corridors_postgis(database_url: str) -> list[dict[str, Any]]:
    """Compute pattern_corridor_map via PostGIS ST_DWithin / ST_Intersection for road patterns."""
    import psycopg
    from psycopg.rows import dict_row

    sql = """
    SELECT
        p.pattern_id,
        MIN(LEAST(
            ST_LineLocatePoint(p.geom, ST_StartPoint(d.geom)),
            ST_LineLocatePoint(p.geom, ST_EndPoint(d.geom))
        )) * p.total_length_m AS start_dist_m,
        MAX(GREATEST(
            ST_LineLocatePoint(p.geom, ST_StartPoint(d.geom)),
            ST_LineLocatePoint(p.geom, ST_EndPoint(d.geom))
        )) * p.total_length_m AS end_dist_m,
        c.corridor_id
    FROM transit_patterns p
    JOIN transit_routes r ON r.route_id = p.route_id
    JOIN traffic_corridors c ON ST_DWithin(p.geom::geography, c.geom::geography, 250)
    CROSS JOIN LATERAL ST_Dump(
        ST_CollectionExtract(
            ST_Intersection(p.geom, ST_Buffer(c.geom::geography, 250)::geometry),
            2
        )
    ) AS d
    WHERE r.mode_category <> 'rail'
      AND NOT ST_IsEmpty(d.geom)
      AND GeometryType(d.geom) = 'LINESTRING'
    GROUP BY p.pattern_id, p.total_length_m, c.corridor_id
    HAVING (
        MAX(GREATEST(
            ST_LineLocatePoint(p.geom, ST_StartPoint(d.geom)),
            ST_LineLocatePoint(p.geom, ST_EndPoint(d.geom))
        )) - MIN(LEAST(
            ST_LineLocatePoint(p.geom, ST_StartPoint(d.geom)),
            ST_LineLocatePoint(p.geom, ST_EndPoint(d.geom))
        ))
    ) * p.total_length_m > 20.0
    """
    rows: list[dict[str, Any]] = []
    with psycopg.connect(database_url, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE pattern_corridor_map")
        for row in cur.execute(sql).fetchall():
            rows.append(dict(row))
        cur.executemany(
            "INSERT INTO pattern_corridor_map VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            [(m["pattern_id"], m["start_dist_m"], m["end_dist_m"], m["corridor_id"]) for m in rows],
        )
    return rows


def _prune_old_snapshots(out_dir: Path, keep_version: str) -> None:
    """Remove unreferenced core/patterns/rest snapshot files from older versions."""
    if not out_dir.is_dir():
        return
    for prefix in ("core-", "patterns-", "rest-"):
        for fpath in out_dir.glob(f"{prefix}*.json*"):
            if f"{prefix}{keep_version}.json" not in fpath.name:
                fpath.unlink(missing_ok=True)


def build_unified_dataset(
    *,
    timetable_dirs: list[Path] = (),  # type: ignore[assignment]
    gtfs_zips: list[Path] = (),       # type: ignore[assignment]
    corridors_preset: str | None = None,
    gtfs_tier: str = "all",
    shape_tolerance_m: float = 3.5,
) -> dict[str, Any]:
    """Merge multiple timetable dirs + GTFS zips + corridor preset into one namespaced dataset."""
    routes: list[dict[str, Any]] = []
    stops: list[dict[str, Any]] = []
    patterns: list[dict[str, Any]] = []
    trips: list[dict[str, Any]] = []
    stop_times: list[dict[str, Any]] = []

    for tt_dir in timetable_dirs:
        meta = _resolve_timetable_meta(tt_dir)
        ns_prefix = f"{str(meta.get('namespace') or meta['route_id']).rstrip(':')}:"
        tracks = load_tracks_from_dir(tt_dir)
        raw = build_timetable_dataset(
            None,
            tt_dir / "stops.csv",
            tt_dir / "timetable.csv",
            tracks=tracks,
            route_id=str(meta["route_id"]),
            short_name=str(meta.get("short_name") or meta["route_id"]),
            long_name=str(meta.get("long_name") or meta["route_id"]),
            operator_code=str(meta.get("operator_code") or ns_prefix.rstrip(":")),
            mode_category=str(meta.get("mode_category") or "rail"),
            color_hex=str(meta.get("color_hex") or "#DC2626"),
            car_length_m=float(meta.get("car_length_m") or 20.0),
        )
        ns_ds = _namespace_dataset(raw, ns_prefix)
        routes.extend(ns_ds["routes"])
        stops.extend(ns_ds["stops"])
        patterns.extend(ns_ds["patterns"])
        trips.extend(ns_ds["trips"])
        stop_times.extend(ns_ds["stop_times"])

    for idx, zpath in enumerate(gtfs_zips):
        prefix = "TJ:" if len(gtfs_zips) == 1 else f"TJ{idx + 1}:"
        gtfs_ds = read_gtfs(
            zpath,
            prefix=prefix,
            tier=gtfs_tier,
            shape_tolerance_m=shape_tolerance_m,
        )
        routes.extend(gtfs_ds["routes"])
        stops.extend(gtfs_ds["stops"])
        patterns.extend(gtfs_ds["patterns"])
        trips.extend(gtfs_ds["trips"])
        stop_times.extend(gtfs_ds["stop_times"])

    corridors: list[dict[str, Any]] = []
    if corridors_preset:
        if corridors_preset not in CORRIDOR_PRESETS:
            raise ValueError(f"Unknown corridors preset: {corridors_preset!r}")
        corridors = CORRIDOR_PRESETS[corridors_preset]()

    rail_route_ids = {r["route_id"] for r in routes if r["mode_category"] == "rail"}
    corridor_map = [
        m
        for p in patterns
        if p["route_id"] not in rail_route_ids
        for m in map_corridors(p, corridors)
    ]

    return dict(
        routes=routes,
        stops=stops,
        patterns=patterns,
        trips=trips,
        stop_times=stop_times,
        corridors=corridors,
        corridor_map=corridor_map,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build unified multi-operator Jabodetabek transit data.")
    parser.add_argument("--timetable-dir", type=Path, action="append", default=[])
    parser.add_argument("--gtfs-zip", type=Path, action="append", default=[])
    parser.add_argument(
        "--gtfs-tier",
        choices=("brt", "bus", "all"),
        default="bus",
        help="GTFS route filter: 'brt' (BRT only), 'bus' (default; excludes Mikrotrans for 2vCPU/4GB VPS), 'all'",
    )
    parser.add_argument(
        "--shape-tolerance-m",
        type=float,
        default=3.5,
        help="RDP polyline simplification tolerance in metres for GTFS shapes (0 disables)",
    )
    parser.add_argument("--corridors-preset", choices=sorted(CORRIDOR_PRESETS), default=None)
    parser.add_argument("--output", type=Path, default=Path("data/static"))
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument("--clean", action="store_true", help="Truncate existing transit tables before import")
    parser.add_argument("--prune-static", action="store_true", help="Delete older snapshot versions from output dir")
    args = parser.parse_args()

    if not args.timetable_dir and not args.gtfs_zip:
        parser.error("Provide at least one --timetable-dir or --gtfs-zip")

    data = build_unified_dataset(
        timetable_dirs=list(args.timetable_dir),
        gtfs_zips=list(args.gtfs_zip),
        corridors_preset=args.corridors_preset,
        gtfs_tier=args.gtfs_tier,
        shape_tolerance_m=args.shape_tolerance_m,
    )

    if args.database_url:
        from backend.database import import_data

        if args.clean:
            clean_database(args.database_url)
        locate_with_postgis(data, args.database_url)
        import_data(args.database_url, data)
        if data["corridors"]:
            pg_maps = map_corridors_postgis(args.database_url)
            if pg_maps:
                data["corridor_map"] = pg_maps

    version = write_snapshots(data, args.output)
    if args.clean or args.prune_static:
        _prune_old_snapshots(args.output, version)
    print(
        f"Unified snapshot {version}: {len(data['routes'])} routes, {len(data['stops'])} stops, "
        f"{len(data['trips'])} trips, {len(data['corridors'])} corridors, "
        f"{len(data['corridor_map'])} corridor mappings -> {args.output}"
    )


if __name__ == "__main__":
    main()
