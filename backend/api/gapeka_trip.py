"""Read planned GAPEKA itinerary, clearly distinguish inferred stop times."""
from collections import defaultdict
from datetime import date
from pathlib import Path
import json
import re

from backend.kci_timing import kci_calls
from backend.schedule import official_kci, dated_snapshot_routes, planned_day_allowed
from backend.workers.transit_simulator import load_snapshots


def load_gapeka_details(root: Path):
    manifest=json.loads((root/"manifest.json").read_text(encoding="utf-8"))
    version=manifest.get("version","")
    if (manifest.get("schedule_audit")!="trusted_only" or not re.fullmatch("[a-f0-9]{16}",version)
            or any(manifest["files"].get(g)!=f"{g}-{version}.json" for g in ("core","patterns","rest"))):
        return {}
    data=load_snapshots(str(root))
    routes={r["route_id"]:r for r in data["routes"]}
    patterns={p["pattern_id"]:p for p in data["patterns"]}
    names={s["stop_id"]:s["name"] for s in data["stops"]}
    times=defaultdict(list)
    for row in data["stop_times"]:
        times[row["trip_id"]].append(row)
    dated=dated_snapshot_routes(data)
    results={}
    for t in data["trips"]:
        if not t.get("gapeka_plan"):
            continue
        route=routes.get(t["route_id"],{})
        refs=sorted(patterns.get(t["pattern_id"],{}).get("stops",[]),key=lambda s:s["stop_seq"])
        rows=sorted(times[t["trip_id"]],key=lambda r:r["stop_seq"])
        if (len(rows)<2 or [r["stop_seq"] for r in rows]!=[s["stop_seq"] for s in refs]
            or any(s["stop_id"] not in names for s in refs)):
            continue
        rows = kci_calls(t, rows, refs, patterns[t["pattern_id"]].get("max_estimated_speed_mps"))
        results[t["trip_id"]]=(t,route,dated,[
            {"stop_id":s["stop_id"],"name":names[s["stop_id"]],
             "arrival_seconds":r["arrival_sec"] if i and (i == len(rows)-1 or not official_kci(t["gapeka_plan"])
                or r.get("arrival_explicit") or (not r.get("arrival_model") and r["arrival_sec"] != r["departure_sec"])) else None,
             **({"estimated_arrival_seconds": r["arrival_sec"], "arrival_model": r["arrival_model"]}
                if r.get("arrival_model") else {}),
             **({"estimated_ready_seconds": r["staging_sec"]} if "staging_sec" in r else {}),
             "departure_seconds":r["departure_sec"] if i<len(rows)-1 else None,
             "time_estimated":r.get("time_estimated") is True}
            for i,(s,r) in enumerate(zip(refs,rows))])
    return results


def gapeka_itinerary(index, vehicle_id):
    day_text,sep,tid=vehicle_id.partition(":")
    if not sep or tid not in index:
        return None
    try:
        day=date.fromisoformat(day_text)
        if day.isoformat()!=day_text:return None
    except ValueError:
        return None
    trip,route,dated,stops=index[tid]
    if not planned_day_allowed(route,trip,day,dated):
        return None
    row = trip.get("kci_row", {})
    return {"vehicle_id":vehicle_id,"train_number":trip["train_number"],"route_id":trip["route_id"],
            "capture_date":trip["gapeka_plan"]["source_retrieved_at"],"service_date":day_text,
            "source":"gapeka_planned","source_label":trip["gapeka_plan"]["source_label"],
            "continues_as":row.get("continues_as") if (day,row.get("continuation_route")) not in dated else None,
            "previous_train":row.get("previous_train") if (day,row.get("previous_route")) not in dated else None,
            "partial":not official_kci(trip["gapeka_plan"]),"origin":stops[0]["name"],
            "destination":stops[-1]["name"],"stops":stops}

def gapeka_departures(index, line, station, day, metadata=None):
    route_id="KRL:"+{"rangkasbitung":"RANGKAS","tanjungpriuk":"TANJUNG_PRIUK"}.get(line,line.upper())
    rows=[]
    eligible=False
    for tid,(trip,route,dated,stops) in index.items():
        if trip["route_id"]!=route_id or not planned_day_allowed(route,trip,day,dated):
            continue
        eligible=True
        if metadata is not None:
            metadata.update(source_label=trip["gapeka_plan"]["source_label"],
                            partial=not official_kci(trip["gapeka_plan"]))
        for stop in stops:
            sec=stop["departure_seconds"]
            if stop["stop_id"]!="KRL:"+station or sec is None:
                continue
            h,rem=divmod(sec%86400,3600)
            m,s=divmod(rem,60)
            rows.append({"time":f"{h:02d}:{m:02d}:{s:02d}","service_seconds":sec,
                         "train_id":trip["train_number"],"dest":stops[-1]["name"],"route":line,
                         "time_estimated":stop["time_estimated"],"vehicle_id":f"{day}:{tid}"})
    rows.sort(key=lambda r:(r["service_seconds"],r["train_id"]))
    return rows if eligible else None
