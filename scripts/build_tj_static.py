"""Offline, static-only Transjakarta layer for a trusted JDTrack bundle."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

from backend.api.openkrl import load_kci_snapshot_board
from backend.geometry import (build_cumulative_distances, haversine_m,
                              interpolate_on_pattern, locate_stops_along_pattern)
from backend.schedule import audited_schedule_data
from backend.workers.transit_simulator import load_snapshots
from scripts.build_static_transit import write_snapshots

SHA = "6e494603b318cc32b614dc82123521fae31d9325f32898fd41e20fe5f59a8c01"
SOURCE = "https://ppid.transjakarta.co.id/informasi/berkala/gtfs"
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def read_feed(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA:
        raise ValueError("Review new feed, calendar and catalogue before replacing the pinned release")
    with ZipFile(path) as archive:
        def read(name):
            with archive.open(name + ".txt") as src:
                return list(csv.DictReader(io.TextIOWrapper(src, encoding="utf-8-sig")))
        if archive.testzip() or read("calendar_dates") or read("agency")[0]["agency_timezone"] != "Asia/Jakarta":
            raise ValueError("Unexpected calendar exceptions, timezone or corrupt archive")
        return {n:read(n) for n in ("routes","calendar","trips","frequencies","stop_times","shapes","stops")}


def group(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def point(x, y):
    lon, lat = float(x), float(y)
    if not (106.3 < lon < 107.5 and -7 < lat < -5.7):
        raise ValueError("Outside Jabodetabek")
    return lon, lat


def geometry(shape, times, stops):
    # Source distances can regress or exceed the shape. Match successive
    # platforms locally in travel order, including the return leg of loops.
    coords = [point(p["shape_pt_lon"],p["shape_pt_lat"])
              for p in sorted(shape,key=lambda s:int(s["shape_pt_sequence"]))]
    cum = build_cumulative_distances(coords)
    if len(times) < 2 or max(b-a for a,b in zip(cum,cum[1:])) > 2500:
        raise ValueError("Incomplete path")
    refs = []
    platforms = [stops[row["stop_id"]] for row in times]
    points = [point(p["stop_lon"],p["stop_lat"]) for p in platforms]
    distances = locate_stops_along_pattern(coords,cum,points)
    if any(a > b for a,b in zip(distances,distances[1:])):
        raise ValueError("Out of order")
    for seq, (row, xy, distance) in enumerate(zip(times,points,distances,strict=True)):
        snapped = interpolate_on_pattern(coords,cum,distance)[:2]
        if haversine_m(xy,snapped) > 120:
            raise ValueError("Off path")
        refs.append(dict(stop_id="TJ:"+row["stop_id"], stop_seq=seq, stop_dist_m=distance,
                         dwell_sec=0, pickup=row["pickup_type"]!="1", dropoff=row["drop_off_type"]!="1"))
    return dict(coords=coords,cum_dist_m=cum,total_length_m=cum[-1],stops=refs)


def intervals(windows, calendar):
    result = []
    mask = sum(1<<i for i,k in enumerate(DAYS) if calendar[k]=="1")
    for w in sorted(windows,key=lambda x:x["start_time"]):
        start, end = w["start_time"], w["end_time"]
        headway = int(w["headway_secs"])
        if (not mask or not 0 < headway or start >= end or w["exact_times"] not in ("0","1")
                or (result and start < result[-1]["end"])):
            raise ValueError("Invalid or overlapping service intervals")
        result.append(dict(start=start,end=end,seconds=headway,exact=w["exact_times"]=="1",
                           days=mask,since=calendar["start_date"],until=calendar["end_date"]))
    if not result:
        raise ValueError("No service windows")
    return result


def layer(feed):
    shapes = group(feed["shapes"],"shape_id")
    times = group(feed["stop_times"],"trip_id")
    windows = group(feed["frequencies"],"trip_id")
    calendar = {r["service_id"]:r for r in feed["calendar"]}
    stops = {r["stop_id"]:r for r in feed["stops"]}
    variants = defaultdict(list)
    patterns, rejected, used = [], {}, set()
    for t in feed["trips"]:
        tid, rid = t["trip_id"], t["route_id"]
        service = intervals(windows[tid],calendar[t["service_id"]])
        ordered = sorted(times[tid],key=lambda s:int(s["stop_sequence"]))
        try:
            geom = geometry(shapes[t["shape_id"]], ordered, stops)
        except ValueError as error:
            rejected[tid] = str(error)
            continue
        pid = "TJ:static:"+tid
        patterns.append(dict(pattern_id=pid,route_id="TJ:"+rid,direction_id=int(t["direction_id"]),**geom))
        used.update(s["stop_id"] for s in ordered)
        variants[rid].append(dict(pattern=pid,destination=t["trip_headsign"],windows=service))
    routes = []
    for r in feed["routes"]:
        rid = r["route_id"]
        if not variants[rid]:
            continue
        routes.append(dict(route_id="TJ:"+rid, short_name=rid,long_name=r["route_long_name"],
            operator_code="TJ", mode_category="brt" if r["route_desc"]=="BRT" else "mixed",
            color_hex="#"+r["route_color"],traffic_weight=0,schedule_provenance="headway_only",
            attribution="PT Transportasi Jakarta", license="CC BY 4.0",source_url=SOURCE,
            source_sha256=SHA,source_retrieved_at="2027-01-02",source_label="GTFS Static Transjakarta",
            tj=dict(category=r["route_desc"],catalogued=rid not in {"1X","7X","8P","S12R","S14R","S31R"},
                    variants=variants[rid])))
    platforms = [dict(stop_id="TJ:"+s,name=stops[s]["stop_name"],lon=float(stops[s]["stop_lon"]),
                      lat=float(stops[s]["stop_lat"]), default_dwell_s=0) for s in sorted(used)]
    return dict(routes=routes,patterns=patterns,stops=platforms),rejected


def merge(base, overlay):
    if audited_schedule_data(base) != base or any(t["route_id"].startswith("TJ:") for t in base["trips"]):
        raise ValueError("Use a trusted base without TJ simulation")
    result = {**base,"schedule_audit":"trusted_only"}
    for key, field in (("routes","route_id"),("patterns","route_id"),("stops","stop_id")):
        result[key] = [r for r in base[key] if not r[field].startswith("TJ:")] + overlay[key]
    result["corridor_map"] = [m for m in base["corridor_map"] if not m["pattern_id"].startswith("TJ:")]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("feed","base","output"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--simulate-tj", action="store_true", help="Export validated bus timing offsets")
    args = parser.parse_args()
    if args.output.exists() or args.base.resolve() in args.output.resolve().parents:
        parser.error("Use a new output outside the original bundle")
    board = load_kci_snapshot_board(args.base)
    base = load_snapshots(str(args.base))
    if board:
        base["kci_departures"] = board
    feed = read_feed(args.feed)
    overlay, rejected = layer(feed)
    if args.simulate_tj:
        from scripts.tj_motion import add_motion
        rejected.update(add_motion(overlay, group(feed["stop_times"], "trip_id")))
    data = merge(base,overlay)
    args.output.mkdir(parents=True,exist_ok=False)
    version = write_snapshots(data,args.output,compress_brotli=False)
    report = dict(version=version,source=SOURCE,sha256=SHA,rejected=rejected,
                  counts={k:len(v) for k,v in overlay.items()})
    (args.output/"tj-audit.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(version,report["counts"],Counter(rejected.values()))


if __name__ == "__main__":
    main()
