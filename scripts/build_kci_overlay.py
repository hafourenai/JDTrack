"""Build a date-specific KCI overlay for the normal JDTrack API and simulator.

The source is the user's sanitized local snapshot, not a verified service calendar.
No database writes, network calls, automatic publication or baseline changes.
"""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path

from backend.schedule import audited_schedule_data, route_metadata
from backend.workers.transit_simulator import load_snapshots, ScheduleIndex
from scripts.build_static_transit import write_snapshots
from scripts.kci_snapshot_pilot import ROOT, build_pilot, reviewed_next_day_ids, service_seconds, station_code

SOURCE_LABEL = "Snapshot jadwal KCI (parsial; tanggal layanan belum terverifikasi)"


def hms(seconds: int) -> str:
    h, remainder = divmod(seconds % 86400, 3600)
    m, s = divmod(remainder, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def build_overlay(base: dict, source: dict, capture_day: date, digest: str, *,
                  next_day_ids: frozenset[str] = frozenset()) -> tuple[dict, dict]:
    pilot, report = build_pilot(source, base, capture_day, next_day_ids=next_day_ids)
    if report["rejected"]:
        raise ValueError("Unmapped or infeasible KCI trips must be reviewed before building an overlay")
    replaced = {t["route_id"] for t in pilot["trips"]}
    if not replaced:
        raise ValueError("No usable KCI trips for the requested date")
    captured = capture_day.isoformat()
    # These dates restrict the local replay; they do not certify operator service.
    new_routes = {
        r["route_id"]: {**r, **route_metadata({
            **r, "schedule_provenance": "kci_snapshot_unverified",
            "source_label": SOURCE_LABEL, "source_url": "https://www.kci.id/",
            "source_retrieved_at": captured, "source_effective_from": captured,
            "source_effective_until": captured, "source_sha256": digest,
            "license": None, "attribution": None,
        }), "traffic_weight": 0.0}
        for r in pilot["routes"] if r["route_id"] in replaced
    }
    removed_trip_ids = {t["trip_id"] for t in base["trips"] if t["route_id"] in replaced}
    removed_pattern_ids = {p["pattern_id"] for p in base["patterns"] if p["route_id"] in replaced}
    ids = {t["trip_id"]: f"kci:{captured}:{t['trip_id']}" for t in pilot["trips"]}
    new_trips = [{**t, "trip_id": ids[t["trip_id"]], "service_date": captured} for t in pilot["trips"]]
    new_times = [{**t, "trip_id": ids[t["trip_id"]]} for t in pilot["stop_times"]]
    trips = [t for t in base["trips"] if t["trip_id"] not in removed_trip_ids] + new_trips
    if len({t["trip_id"] for t in trips}) != len(trips):
        raise ValueError("Duplicate trip identifier")
    patterns = [p for p in base["patterns"] if p["pattern_id"] not in removed_pattern_ids] + pilot["patterns"]
    if len({p["pattern_id"] for p in patterns}) != len(patterns):
        raise ValueError("Duplicate pattern identifier")

    # Derive a dated, partial board from the same source used for positions.
    # Exclude terminal stops, whose reported time is not a boarding departure.
    itinerary = source["records_by_capture_date"][captured]["itineraries"]
    boards: dict = {rid.split(":")[1].lower(): {} for rid in replaced}
    for trip in pilot["trips"]:
        rows = itinerary[trip["trip_id"]]["rows"]
        seconds = service_seconds(rows, next_day=trip['trip_id'] in next_day_ids)
        line = trip["route_id"].split(":")[1].lower()
        for row in rows:
            station = station_code(row["station_id"]).split(":")[1]
            boards[line].setdefault(station, [])
        for row, sec in zip(rows[:-1], seconds[:-1]):
            station = station_code(row["station_id"]).split(":")[1]
            boards[line].setdefault(station, []).append({
                "time": hms(sec), "service_seconds": sec, "train_id": trip["train_number"],
                "dest": rows[-1]["station_name"], "route": line,
            })
    for stations in boards.values():
        for entries in stations.values():
            entries.sort(key=lambda row: (row["service_seconds"], row["train_id"]))

    overlay = {
        **base,
        "routes": [new_routes.get(r["route_id"], r) for r in base["routes"]],
        "patterns": patterns,
        "trips": trips,
        "stop_times": [t for t in base["stop_times"] if t["trip_id"] not in removed_trip_ids] + new_times,
        "corridor_map": [c for c in base["corridor_map"] if c["pattern_id"] not in removed_pattern_ids],
        "kci_departures": {
            "source": "kci_snapshot", "capture_date": captured, "partial": True,
            "source_sha256": digest, "lines": boards,
        },
    }
    report["replaced_routes"] = sorted(replaced)
    report["untouched_trip_count"] = len(trips) - len(new_trips)
    report["capture_date"] = captured
    report["next_day_train_ids"] = sorted(next_day_ids & {t['trip_id'] for t in pilot['trips']})
    return overlay, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--base", type=Path, default=ROOT / "data" / "static")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-partial", action="store_true",
                        help="Explicitly accept incomplete, unverified KCI line coverage.")
    args = parser.parse_args()
    if not args.allow_partial:
        parser.error("Snapshot completeness is unverified; --allow-partial is required for a local/staging trial")
    raw = args.snapshot.read_bytes()
    target = args.output.resolve()
    # A new, distinct output directory is required; never overwrite the normal feed.
    if target.exists() or target == args.base.resolve() or args.base.resolve() in target.parents:
        parser.error("Choose a new output directory outside the baseline")
    source = json.loads(raw)
    ids = reviewed_next_day_ids(args.snapshot, args.date, source, raw)
    artifact, report = build_overlay(load_snapshots(str(args.base)), source,
                                     args.date, hashlib.sha256(raw).hexdigest(), next_day_ids=ids)
    previous_count = len(artifact['trips'])
    artifact = audited_schedule_data(artifact)
    artifact['schedule_audit'] = 'trusted_only'
    report['quarantined_untrusted_trips'] = previous_count - len(artifact['trips'])
    report['active_template_count'] = len(artifact['trips'])
    schedule = ScheduleIndex(artifact, trusted_only=True)
    if len(schedule.templates) != len(artifact["trips"]):
        raise RuntimeError("ScheduleIndex omitted trips; overlay not written")
    del schedule
    version = write_snapshots(artifact, target, compress_brotli=False)
    print(json.dumps({**report, "version": version, "output": str(target)}, indent=2))


if __name__ == "__main__":
    main()
