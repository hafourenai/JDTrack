"""Remove unaudited timetable rows without modifying route geometry or telemetry.

Static mode writes a new baseline directory. Database mode previews by default;
--apply deletes only the rejected trip IDs and their dependent stop times.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.schedule import audited_schedule_data, trusted_trip


def rejected_trip_ids(routes: list[dict], trips: list[dict]) -> list[str]:
    by_id = {r["route_id"]: r for r in routes}
    return sorted(t["trip_id"] for t in trips
                  if not trusted_trip(by_id.get(t["route_id"], {}), t))


def clean_static(source: Path, target: Path) -> dict:
    from backend.workers.transit_simulator import load_snapshots
    from scripts.build_static_transit import write_snapshots

    source, target = source.resolve(), target.resolve()
    if target.exists() or source in target.parents:
        raise ValueError("Choose a new output directory outside the existing snapshot")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if "kci_departures" in manifest["files"]:
        raise ValueError("Use build_kci_overlay for KCI snapshots, not baseline cleanup")
    # VPS deployments sometimes seed just the core and patterns.
    rest_name = manifest["files"].get("rest")
    has_rest = bool(rest_name and (source / rest_name).is_file())
    baseline = load_snapshots(str(source), include_rest=has_rest)
    for key in ("trips", "stop_times", "corridors", "corridor_map"):
        baseline.setdefault(key, [])
    cleaned = audited_schedule_data(baseline)
    cleaned["schedule_audit"] = "trusted_only"
    version = write_snapshots(cleaned, target, compress_brotli=False)
    return {
        "version": version, "routes": len(cleaned["routes"]),
        "stops": len(cleaned["stops"]), "patterns": len(cleaned["patterns"]),
        "removed_trips": len(baseline["trips"]) - len(cleaned["trips"]),
        "removed_stop_times": len(baseline["stop_times"]) - len(cleaned["stop_times"]),
        "remaining_trips": len(cleaned["trips"]), "input_has_rest": has_rest,
    }


def clean_database(*, apply: bool = False) -> dict:
    import psycopg
    from psycopg.rows import dict_row
    from backend.config import Settings

    with psycopg.connect(Settings().database_url, row_factory=dict_row) as conn:
        if apply:
            # Prevent a concurrent importer from changing the selected timetable.
            conn.execute("LOCK TABLE transit_routes, transit_trips, transit_stop_times IN SHARE ROW EXCLUSIVE MODE")
        else:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        routes = list(conn.execute("SELECT * FROM transit_routes").fetchall())
        for route in routes:
            for key in ("source_retrieved_at", "source_effective_from", "source_effective_until"):
                if route.get(key) is not None:
                    route[key] = route[key].isoformat()
        trips = list(conn.execute("SELECT trip_id, route_id FROM transit_trips").fetchall())
        ids = rejected_trip_ids(routes, trips)
        stop_times = conn.execute(
            "SELECT count(*) AS n FROM transit_stop_times WHERE trip_id = ANY(%s)", (ids,)
        ).fetchone()["n"]
        if apply and ids:
            conn.execute("DELETE FROM transit_stop_times WHERE trip_id = ANY(%s)", (ids,))
            conn.execute("DELETE FROM transit_trips WHERE trip_id = ANY(%s)", (ids,))
        return {
            "applied": apply, "removed_trips" if apply else "would_remove_trips": len(ids),
            "removed_stop_times" if apply else "would_remove_stop_times": stop_times,
            "remaining_trips": len(trips) - len(ids),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    static = sub.add_parser("static")
    static.add_argument("--source", type=Path, required=True)
    static.add_argument("--output", type=Path, required=True)
    database = sub.add_parser("database")
    database.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = (clean_static(args.source, args.output) if args.mode == "static"
              else clean_database(apply=args.apply))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
