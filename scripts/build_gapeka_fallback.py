"""Build a separate production-compatible bundle with approved GAPEKA fallback.

The actual dated snapshots are retained byte-for-byte as rows. The simulator
suppresses planning trips for any route/day with an actual snapshot.
"""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path

from backend.api.openkrl import load_kci_snapshot_board
from backend.schedule import audited_schedule_data, GAPEKA_PLANNED
from backend.workers.transit_simulator import ScheduleIndex, load_snapshots, WIB
from scripts.build_static_transit import write_snapshots
from scripts.gapeka_schedule_audit import SOURCE_SHA256,SOURCE_URL
from scripts.gapeka_schedule_pilot import add_jatake,add_north_and_priok,build_pilot


def build_fallback(existing, source, geometry, *, start, end, blocked):
    if start>end or (end-start).days>31:
        raise ValueError("Use a bounded review window of at most 31 days")
    if any(d<start or d>end for d in blocked):
        raise ValueError("Excluded dates must be within the window")
    pilot,report=build_pilot(source,geometry,service_day=start)
    actual=audited_schedule_data(existing)
    # Existing production data must already be trusted.
    if actual["trips"] != existing["trips"] or actual["stop_times"] != existing["stop_times"]:
        raise ValueError("Base contains unaudited trips")
    plan={
        "schedule_provenance":GAPEKA_PLANNED,
        "source_label":"GAPEKA 2026 - jadwal rencana",
        "source_url":SOURCE_URL,"source_sha256":SOURCE_SHA256,
        "source_retrieved_at":source["retrieved_at"],
        "source_effective_from":start.isoformat(),"source_effective_until":end.isoformat(),
        "excluded_service_dates":sorted(d.isoformat() for d in blocked),
        "attribution":"DJKA Kemenhub", "license":None,
    }
    remap={}
    trips=[]
    for t in pilot["trips"]:
        ident=f"gapeka:{t['route_id'].removeprefix('KRL:')}:{t['train_number']}"
        remap[t["trip_id"]]=ident
        trips.append({**{k:v for k,v in t.items() if k!="service_date"},
                      "trip_id":ident,"service_mask":127,"gapeka_plan":plan})
    def add_rows(key, old, new):
        ids={r[key] for r in old}
        if len({r[key] for r in new})!=len(new):
            raise ValueError(f"Duplicate {key} in new baseline")
        # Old geometry/route details always win. Trip and pattern IDs have
        # their own namespace and a collision must never be silently ignored.
        if key in {"trip_id","pattern_id"} and ids & {r[key] for r in new}:
            raise ValueError(f"Duplicate {key} in baseline")
        return [*old,*[r for r in new if r[key] not in ids]]
    merged={**existing,"routes":add_rows("route_id",existing["routes"],pilot["routes"]),
            "stops":add_rows("stop_id",existing["stops"],pilot["stops"]),
            "patterns":add_rows("pattern_id",existing["patterns"],pilot["patterns"]),
            "trips":add_rows("trip_id",existing["trips"],trips),
            "stop_times":[*existing["stop_times"],
             *[{**row,"trip_id":remap[row["trip_id"]]} for row in pilot["stop_times"]]],
            "schedule_audit":"trusted_only"}
    trusted=audited_schedule_data(merged)
    if trusted["trips"]!=merged["trips"] or trusted["stop_times"]!=merged["stop_times"]:
        raise ValueError("Fallback failed production admission guard")
    index=ScheduleIndex(merged,trusted_only=True)
    if len(index.templates)!=len(merged["trips"]):
        raise ValueError("Simulator dropped templates")
    report.update({"base_trips":len(existing["trips"]),"fallback_templates":len(trips),
                   "start":start.isoformat(),"end":end.isoformat(),"excluded_dates":plan["excluded_service_dates"]})
    return merged,report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("--base",type=Path,required=True)
    p.add_argument("--geometry",type=Path,default=Path("data/static"))
    p.add_argument("--start",type=date.fromisoformat,required=True)
    p.add_argument("--end",type=date.fromisoformat,required=True)
    p.add_argument("--exclude",type=date.fromisoformat,action="append",default=[])
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if a.output.exists() or a.base.resolve() in a.output.resolve().parents:
        p.error("Choose a new bundle outside the active base")
    source=json.loads(a.source.read_text(encoding="utf-8"))
    base=load_snapshots(str(a.base))
    board=load_kci_snapshot_board(a.base)
    if board:base["kci_departures"]=board
    geometry=add_north_and_priok(add_jatake(load_snapshots(str(a.geometry))))
    merged,report=build_fallback(base,source,geometry,start=a.start,end=a.end,blocked=set(a.exclude))
    report["version"]=write_snapshots(merged,a.output,compress_brotli=False)
    print(json.dumps({k:v for k,v in report.items() if k not in {"trip_audit","rejected"}} |
        {"rejections_by_reason":dict(Counter(report["rejected"].values()))},indent=2))


if __name__=="__main__":
    main()
