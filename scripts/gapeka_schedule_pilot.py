"""Map GAPEKA planned passenger calls to existing JDTrack rail geometry.

Default is an offline QA pilot. Never treats a planned schedule as an actual
service-day record. An exact dated KCI snapshot takes precedence over planned
trips for its line, so duplicate trains are not introduced.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
import json
import math
from pathlib import Path

from backend.workers.transit_simulator import ScheduleIndex, load_snapshots, WIB
from backend.geometry import project_point_with_offset, build_cumulative_distances, haversine_m
from scripts.fetch_osm_rail import RailGraph, parse_overpass
from scripts.lrtj_schedule_overlay import dense_way
from scripts.gapeka_schedule_audit import SOURCE_SHA256, SOURCE_URL, SOURCE_START
from scripts.kci_snapshot_pilot import MAX_ESTIMATED_SPEED_MPS, validate_pilot, station_code

SUPPORTED = {"BOGOR", "CIKARANG", "RANGKAS", "TANGERANG", "TANJUNG_PRIUK"}
# Known public station-code aliases in the official PDF and existing geometry.
ALIASES = {"GRG": "GGL", "TLM": "MTM", "SUDB": "BNC",
           "CC": "CCY", "THI": "TTI"}


def normalized_code(code):
    return station_code(ALIASES.get(code, code))


def add_jatake(geometry, osm_path=Path("data/real/krl-rangkasbitung/raw_overpass.json")):
    """Add the officially opened Jatake station using the existing OSM node."""
    if any(s["stop_id"] == "KRL:JTK" for s in geometry["stops"]):
        return geometry
    osm = json.loads(osm_path.read_text(encoding="utf-8"))
    nodes = [e for e in osm["elements"] if e["type"] == "node" and
             e.get("tags", {}).get("railway") == "station" and e.get("tags", {}).get("name") == "Jatake"]
    if len(nodes) != 1:
        raise ValueError("Missing unique Jatake OSM station")
    node = nodes[0]
    point = (node["lon"],node["lat"])
    station = {"stop_id":"KRL:JTK", "name":"Jatake", "lon":point[0],"lat":point[1],"default_dwell_s":20}
    updated = []
    for p in geometry["patterns"]:
        known = {row["stop_id"]:row["stop_dist_m"] for row in p["stops"]}
        if p["route_id"] != "KRL:RANGKAS" or not {"KRL:PRP","KRL:CCY"} <= known.keys():
            updated.append(p)
            continue
        distance,offset,*_ = project_point_with_offset(p["coords"],p["cum_dist_m"],point)
        if offset > 15 or not min(known["KRL:PRP"],known["KRL:CCY"]) < distance < max(known["KRL:PRP"],known["KRL:CCY"]):
            raise ValueError("Jatake does not match existing rail between PRP and CCY")
        rows = sorted([*p["stops"],{"stop_id":"KRL:JTK","stop_dist_m":distance,"dwell_sec":20}],
                      key=lambda r:r["stop_dist_m"])
        updated.append({**p,"stops":[{**r,"stop_seq":i} for i,r in enumerate(rows)]})
    return {**geometry,"stops":[*geometry["stops"],station],"patterns":updated}


def rail_geometry(geometry, *, raw_path, route_id, sequence, way_names, pattern_name):
    """Use only named public rail ways, snap each station, and reject path gaps."""
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    stops = {s["stop_id"]:s for s in geometry["stops"]}
    point_by_code = {}
    for code in sequence:
        sid = "KRL:" + code
        nodes = [e for e in raw["elements"] if e["type"]=="node" and
                 e.get("tags",{}).get("railway:ref")==code and
                 e.get("tags",{}).get("railway") in {"station","halt"}]
        if sid in stops and route_id=="KRL:CIKARANG" and code in sequence[:11]:
            point_by_code[code]=(stops[sid]["lon"],stops[sid]["lat"])
        elif len(nodes) == 1:
            n = nodes[0]
            point_by_code[code]=(n["lon"],n["lat"])
            if sid not in stops:
                stops[sid]={"stop_id":sid,"name":n["tags"]["name"],"lon":n["lon"],"lat":n["lat"],"default_dwell_s":20}
            elif haversine_m(point_by_code[code],(stops[sid]["lon"],stops[sid]["lat"]))>80:
                raise ValueError(f"Conflicting OSM station position {code}")
        elif not nodes and sid in stops:
            point_by_code[code]=(stops[sid]["lon"],stops[sid]["lat"])
        else:
            raise ValueError(f"Missing unique OSM station {code}")
    raw["elements"] = [e for e in raw["elements"] if e["type"] != "way" or
        (e.get("tags",{}).get("railway")=="rail" and not e.get("tags",{}).get("service") and
         any(all(word in e.get("tags",{}).get("name","") for word in names) for names in way_names))]
    ways,_=parse_overpass(raw,("rail",))
    graph=RailGraph([dense_way(w) for w in ways],tolerance_m=15)
    station_points=[point_by_code[c] for c in sequence]
    ids=[]
    for point in station_points:
        node,offset=graph.nearest_node(*point)
        if offset>30:
            raise ValueError("Rail station snap exceeds 30 m")
        ids.append(node)
    coords, distance_by_station = [graph.coords[ids[0]]], [0.]
    for i,(a,b) in enumerate(zip(ids,ids[1:])):
        path=graph.shortest_path(a,b)
        points=[graph.coords[n] for n in path]
        length=build_cumulative_distances(points)[-1]
        direct=haversine_m(station_points[i],station_points[i+1])
        if not 0.8*direct<=length<=1.4*direct:
            raise ValueError("Unexpected rail detour")
        coords.extend(points[1:])
        distance_by_station.append(distance_by_station[-1]+length)
    # Station-nearest nodes can be on a short parallel platform spur.
    # Remove only a verified tiny backtrack and reproject all stations afterward.
    unique, positions = [], {}
    for point in coords:
        if point in positions:
            j=positions[point]
            loop=sum(haversine_m(a,b) for a,b in zip(unique[j:],unique[j+1:]))
            loop+=haversine_m(unique[-1],point)
            if loop>100:
                raise ValueError("Rail path loops back beyond platform tolerance")
            for discarded in unique[j+1:]:
                del positions[discarded]
            unique=unique[:j+1]
        else:
            positions[point]=len(unique)
            unique.append(point)
    coords=unique
    cum=build_cumulative_distances(coords)
    distance_by_station=[]
    for point in station_points:
        dist,offset,*_=project_point_with_offset(coords,cum,point)
        if offset>30 or (distance_by_station and dist<=distance_by_station[-1]):
            raise ValueError("Station projection invalid after platform correction")
        distance_by_station.append(dist)
    patterns=[]
    for direction in (0,1):
        ordered = sequence if direction==0 else list(reversed(sequence))
        ds = distance_by_station if direction==0 else [cum[-1]-d for d in reversed(distance_by_station)]
        points = coords if direction==0 else list(reversed(coords))
        patterns.append({"pattern_id":f"{route_id}:{pattern_name}:{direction}","route_id":route_id,
                         "direction_id":direction,"coords":points,"cum_dist_m":build_cumulative_distances(points),
                         "total_length_m":cum[-1],
                         "stops":[{"stop_id":"KRL:"+c,"stop_seq":i,"stop_dist_m":d,"dwell_sec":20}
                                  for i,(c,d) in enumerate(zip(ordered,ds))]})
    return {**geometry,"stops":list(stops.values()),"patterns":[*geometry["patterns"],*patterns]}


def add_north_and_priok(geometry, priok_path=Path("data/real/krl-tanjung-priok/raw_overpass.json")):
    geometry=rail_geometry(geometry,
        raw_path=Path("data/real/krl-cikarang/raw_overpass.json"),route_id="KRL:CIKARANG",
        sequence=["CKR","MTM","CIT","TB","BKST","BKS","KRI","CUK","KLDB","BUA","KLD","JNG",
                  "POK","KMT","GST","PSE","KMO","RJW","KPB","JAKK"],
        way_names=[("Jakarta Kota","Cikampek"),("Tanjung Priuk","Kemayoran"),("Jakarta Kota","Tanjung Priuk")],
        pattern_name="north")
    if priok_path.is_file():
        geometry=rail_geometry(geometry,raw_path=priok_path,route_id="KRL:TANJUNG_PRIUK",
            sequence=["JAKK","KPB","AC","JIS","TPK"],way_names=[("Jakarta Kota","Tanjung Priuk")],
            pattern_name="priok")
        route={"route_id":"KRL:TANJUNG_PRIUK","operator_code":"KRL","short_name":"TP",
               "long_name":"Commuter Line Tanjung Priok","mode_category":"rail","traffic_weight":0,
               "color_hex":"#ec88ac","schedule_provenance":"synthetic_estimate"}
        geometry={**geometry,"routes":[*geometry["routes"],route]}
    return geometry


def match_geometry(trip, patterns):
    passenger = [r for r in trip["rows"] if r["kind"] != "pass"]
    sequence = [normalized_code(r["code"]) for r in passenger]
    if len(set(sequence)) != len(sequence):
        raise ValueError("repeated passenger station")
    matches = []
    for pattern in patterns:
        if pattern["route_id"] != "KRL:" + trip["line"]:
            continue
        codes = [s["stop_id"] for s in pattern["stops"]]
        try:
            indices = [codes.index(code) for code in sequence]
        except ValueError:
            continue
        if indices == sorted(indices) and len(set(indices)) == len(indices):
            # Every intermediate mapped stop must occur in the source table.
            source = set(normalized_code(r["code"]) for r in trip["rows"])
            if set(codes[indices[0]:indices[-1]+1]) - source:
                continue
            matches.append((len(codes), pattern["pattern_id"], pattern, indices))
    if not matches:
        raise ValueError("no mapped passenger path")
    _, _, pattern, indices = min(matches, key=lambda x: x[:2])
    stops = [pattern["stops"][i] for i in indices]
    return passenger, pattern, stops, tuple(indices)


def anchor_clock(token, previous):
    if token in {"-", "Berh", "Sb", "Ls"}:
        return None
    h, m, s = map(int, token.split(":"))
    value = h * 3600 + m * 60 + s
    if previous is not None:
        value += previous // 86400 * 86400
        if previous % 86400 >= 22 * 3600 and value % 86400 < 4 * 3600:
            value += 86400
        if value < previous:
            raise ValueError("nonmonotonic official anchors")
    return value


def interpolate_times(rows, stops):
    """Keep exact printed stops; infer missing passenger times by rail distance.

    Missing arrival/departure are explicitly marked as estimates. No pass-through
    station is exposed as a boarding stop. Times cannot violate motion envelope.
    """
    distances = [s["stop_dist_m"] for s in stops]
    times = []
    previous = None
    for i, row in enumerate(rows):
        arr = anchor_clock(row["arrival"], previous)
        dep = anchor_clock(row["departure"], arr if arr is not None else previous)
        if row["kind"] == "stop_timed":
            if i == 0 and arr is None and dep is not None:
                arr = dep
            if i == len(rows)-1 and dep is None and arr is not None:
                dep = arr
            if arr is None or dep is None:
                raise ValueError("invalid printed passenger time")
            previous = dep
        times.append([arr, dep, row["kind"] == "stop_untimed"])
    known = [i for i, row in enumerate(times) if row[0] is not None]
    if not known or known[0] != 0 or known[-1] != len(rows)-1:
        raise ValueError("unbounded timetable")
    for a, b in zip(known, known[1:]):
        start, end = times[a][1], times[b][0]
        length = distances[b] - distances[a]
        if length <= 0 or end <= start:
            raise ValueError("nonpositive anchored segment")
        running = math.ceil(length / MAX_ESTIMATED_SPEED_MPS)
        extra = end-start-running
        if extra < 0:
            raise ValueError("anchored segment exceeds visual speed envelope")
        count = b-a-1
        dwell = min(20, max(0, extra//(count+1))) if count else 0
        travel = end-start-count*dwell
        for i in range(a+1,b):
            fraction = (distances[i]-distances[a])/length
            arrival = start + round(travel*fraction) + (i-a-1)*dwell
            times[i] = [arrival, arrival+dwell, True]
    for i in range(1,len(times)):
        interval = times[i][0] - times[i-1][1]
        if interval <= 0 or (distances[i]-distances[i-1])/interval > MAX_ESTIMATED_SPEED_MPS:
            raise ValueError("inferred segment exceeds visual speed envelope")
    return times


def build_pilot(source, geometry, *, existing=None, service_day):
    if (source.get("schema") != "gapeka-planned-v1" or
        source.get("source_sha256") != SOURCE_SHA256 or
        source.get("source") != SOURCE_URL or service_day.isoformat() < SOURCE_START):
        raise ValueError("Unreviewed source or invalid service date")
    same_day = service_day.isoformat()
    existing_trips = (existing or {}).get("trips", [])
    dated_routes = {t["route_id"] for t in existing_trips if t.get("service_date") == same_day}
    # A partial actual capture still wins across this entire route on its day.
    # Do not silently fill unknown gaps from the planned document.
    route_geometry = {r["route_id"]: r for r in geometry["routes"]}
    patterns, trips, stop_times, audit = {}, [], [], {}
    counts, excluded, rejected = Counter(), Counter(), {}
    for key, t in source["trips"].items():
        line, number = t["line"], t["train_number"]
        rid = "KRL:" + line
        if rid in dated_routes:
            excluded["dated snapshot precedence"] += 1
            continue
        if line not in SUPPORTED or rid not in route_geometry:
            excluded["no reviewed geometry for line"] += 1
            continue
        if t["facultative"]:
            excluded["facultative; service not confirmed"] += 1
            continue
        try:
            rows, p, stops, indices = match_geometry(t, geometry["patterns"])
            times = interpolate_times(rows, stops)
        except ValueError as exc:
            rejected[key] = str(exc)
            continue
        pid = p["pattern_id"] + ":gapeka:" + "-".join(map(str,indices))
        patterns.setdefault(pid, {**p, "pattern_id": pid, "max_estimated_speed_mps": MAX_ESTIMATED_SPEED_MPS,
                                  "stops": [{**s, "stop_seq": i} for i,s in enumerate(stops)]})
        tid = f"gapeka:{same_day}:{line}:{number}"
        trips.append({"trip_id": tid, "route_id": rid, "pattern_id": pid,
                      "service_date": same_day, "service_mask": 1<<service_day.weekday(),
                      "start_sec": times[0][1], "end_sec": times[-1][0],
                      "train_number": number, "headsign": rows[-1]["station"],
                      "car_count_verified": False})
        for i, (arr,dep,estimated) in enumerate(times):
            stop_times.append({"trip_id": tid, "stop_seq": i, "arrival_sec": arr, "departure_sec": dep,
                               "time_estimated": estimated, "source_page": rows[i]["page"]})
        audit[tid] = {"source_key":key, "source_page":t["header_page"],
                      "estimated_stop_count":sum(v[2] for v in times)}
        counts[line] += 1
    # A pilot cannot pass the production trust gate. Day-specific evidence and
    # trip source metadata need to be reviewed before any publication.
    routes = [{**r, "schedule_provenance":"synthetic_estimate", "source_label":"GAPEKA 2026 (planned timetable; service day not verified)",
               "source_url":SOURCE_URL, "source_sha256":SOURCE_SHA256, "traffic_weight":0}
              for rid,r in route_geometry.items() if rid in {t["route_id"] for t in trips}]
    result = {"routes":routes, "patterns":list(patterns.values()), "stops":geometry["stops"],
              "trips":trips, "stop_times":stop_times, "corridor_map":[]}
    report = {"counts":dict(counts), "excluded":dict(excluded), "rejected":rejected,
              "dated_snapshot_routes":sorted(dated_routes), "service_day_verified":False,
              "trip_audit":audit}
    return result, report


def compare_snapshot(source, snapshot, capture_day):
    """Compare raw official anchors with the manually captured KCI times."""
    counts=Counter()
    for tid,entry in snapshot["records_by_capture_date"][capture_day.isoformat()]["itineraries"].items():
        rows=entry["rows"]
        line=rows[0]["ka_name"].removeprefix("COMMUTER LINE ")
        line="RANGKAS" if line=="RANGKASBITUNG" else line
        if line not in {"BOGOR","CIKARANG","BASOETTA","RANGKAS","TANGERANG","TANJUNG_PRIUK"}:
            continue
        trip=source["trips"].get(line+":"+tid)
        if trip is None:
            counts["snapshot_only_or_other_train_id"]+=1
            continue
        counts["matched_train_id"]+=1
        actual={normalized_code(row["station_id"]):row["time_est"] for row in rows}
        for row in trip["rows"]:
            if row["kind"]!="stop_timed":
                continue
            time=row["departure"] if row["departure"]!="-" else row["arrival"]
            observed=actual.get(normalized_code(row["code"]))
            if observed:
                counts["compared_time"]+=1
                counts["identical_time" if observed==time else "different_time"]+=1
    return dict(counts)


def merge_qa_bundle(existing, pilot):
    """Preserve every active row; add only untrusted planned candidates.

    The production trust filter intentionally drops candidate trips. This also
    ensures that a generated QA bundle cannot silently change live positions.
    Existing KCI/LRTJ board data is maintained by the caller.
    """
    route_ids={r["route_id"] for r in pilot["routes"]}
    if route_ids & {t["route_id"] for t in existing["trips"]}:
        raise ValueError("Cannot replace a route with existing schedule rows")
    current_routes={r["route_id"]:r for r in existing["routes"]}
    current_routes.update({r["route_id"]:r for r in pilot["routes"]})
    def combine(old,new,key):
        present={row[key] for row in old}
        if key!="stop_id" and present & {row[key] for row in new}:
            raise ValueError("Duplicate pattern or trip in QA merge")
        return [*old,*(row for row in new if row[key] not in present)]
    return {**existing,"routes":list(current_routes.values()),
            "stops":combine(existing["stops"],pilot["stops"],"stop_id"),
            "patterns":combine(existing["patterns"],pilot["patterns"],"pattern_id"),
            "trips":combine(existing["trips"],pilot["trips"],"trip_id"),
            "stop_times":[*existing["stop_times"],*pilot["stop_times"]]}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--date", type=date.fromisoformat,required=True)
    parser.add_argument("--geometry", type=Path,default=Path("data/static"))
    parser.add_argument("--existing",type=Path)
    parser.add_argument("--snapshot",type=Path,help="Optional actual KCI capture for comparison")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--qa-bundle",type=Path,help="New static bundle with candidates still excluded by production trust gate")
    args=parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new QA output file")
    source=json.loads(args.source.read_text(encoding="utf-8"))
    geometry=add_north_and_priok(add_jatake(load_snapshots(str(args.geometry))))
    existing=load_snapshots(str(args.existing)) if args.existing else None
    data, report=build_pilot(source,geometry,existing=existing,service_day=args.date)
    index=ScheduleIndex(data)
    if len(index.templates)!=len(data["trips"]):
        raise ValueError("Dropped timetable templates")
    report.update(validate_pilot(index))
    if args.snapshot:
        report["snapshot_comparison"]=compare_snapshot(source,json.loads(args.snapshot.read_text(encoding="utf-8")),args.date)
    report["active_at_1030"]=len(index.due(datetime.fromisoformat(args.date.isoformat()+"T10:30:00").replace(tzinfo=WIB)))
    if args.qa_bundle:
        if not args.existing or args.qa_bundle.exists():
            parser.error("--qa-bundle requires --existing and a new destination")
        from backend.api.openkrl import load_kci_snapshot_board
        from backend.schedule import audited_schedule_data
        from scripts.build_static_transit import write_snapshots
        board=load_kci_snapshot_board(args.existing)
        if board is not None:
            existing["kci_departures"]=board
        merged=merge_qa_bundle(existing,data)
        merged["schedule_audit"]="trusted_only"
        active=audited_schedule_data(merged)
        if active["trips"]!=existing["trips"] or active["stop_times"]!=existing["stop_times"]:
            raise ValueError("QA bundle would change existing trusted schedule")
        report["qa_bundle_version"]=write_snapshots(merged,args.qa_bundle,compress_brotli=False)
        report["production_trips_unchanged"]=len(active["trips"])
        report["qa_candidates"]=len(data["trips"])
    args.output.write_text(json.dumps({"data":data,"report":report},ensure_ascii=False),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in {"trip_audit","rejected"}} |
          {"rejections_by_reason":dict(Counter(report["rejected"].values())), "output":str(args.output)},indent=2))


if __name__=="__main__":
    main()
