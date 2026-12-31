"""Create a separate date-bound Basoetta overlay using official passenger stops only."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path

from backend.api.openkrl import load_kci_snapshot_board
from backend.geometry import build_cumulative_distances, haversine_m, interpolate_on_pattern, offset_polyline_m
from backend.schedule import audited_schedule_data, route_metadata
from backend.workers.transit_simulator import ScheduleIndex, load_snapshots
from scripts.build_static_transit import write_snapshots
from scripts.fetch_osm_rail import RailGraph, parse_overpass
from scripts.kci_snapshot_pilot import MAX_ESTIMATED_SPEED_MPS, estimate_arrivals, service_seconds
from scripts.lrtj_schedule_overlay import dense_way

ROUTE = 'KRL:BASOETTA'
LINE = 'COMMUTER LINE BASOETTA'
PASSENGER = ('BOO', 'DPB', 'MRI', 'BNC', 'DU', 'RW', 'BPR', 'BST')
ALIAS = {'SUDB': 'BNC'}
# Operator-published intermediate stops plus DJKA's Bogor extension announcement.
STOPS_SOURCE = 'https://www.kci.id/informasi-publik/berita/catat-6-450-pengguna-per-hari-tarif-promo-commuter-line-basoetta-3-ribu-rupiah-masih-berlaku'
EXTENSION_SOURCE = 'https://djka.kemenhub.go.id/post/view?id=4091'


def passenger_rows(rows: list[dict]) -> list[dict]:
    if not rows or any(r['ka_name'] != LINE for r in rows):
        raise ValueError('Unexpected Basoetta itinerary')
    selected = [{**r, 'station_id': ALIAS.get(r['station_id'], r['station_id'])} for r in rows
                if ALIAS.get(r['station_id'], r['station_id']) in PASSENGER]
    codes = tuple(r['station_id'] for r in selected)
    allowed = (PASSENGER, PASSENGER[::-1], PASSENGER[2:], PASSENGER[2:][::-1])
    if codes not in allowed or codes[0] != ALIAS.get(rows[0]['station_id'], rows[0]['station_id']) or codes[-1] != rows[-1]['station_id']:
        raise ValueError('Missing or unexpected Basoetta passenger stop')
    # Verify the whole source even though pass-through anchors are deliberately not
    # exposed as stops or treated as boarding/departure times.
    service_seconds(rows)
    return selected


def segment(base: dict, origin: str, dest: str) -> list:
    a, b = 'KRL:' + origin, 'KRL:' + dest
    matches = []
    for p in base['patterns']:
        if p['route_id'] not in ('KRL:BOGOR', 'KRL:CIKARANG', 'KRL:TANGERANG'):
            continue
        distances = {s['stop_id']: s['stop_dist_m'] for s in p['stops']}
        if a in distances and b in distances and distances[a] < distances[b]:
            matches.append((distances[b] - distances[a], p['pattern_id'], p, distances[a], distances[b]))
    if not matches:
        raise ValueError(f'No mapped rail path for {origin} â†’ {dest}')
    _, _, p, start, end = min(matches, key=lambda item: item[:2])
    coords, cum = p['coords'], p['cum_dist_m']
    return [interpolate_on_pattern(coords,cum,start)[:2],
            *(tuple(c) for c,d in zip(coords,cum) if start < d < end),
            interpolate_on_pattern(coords,cum,end)[:2]]


def branch_geometry(payload: dict, batu_point: tuple) -> tuple[list, dict, float]:
    # Only named passenger corridor track, never depot/siding ways or airport Skytrain.
    elements = [e for e in payload['elements'] if e['type'] != 'way' or (
        e.get('tags', {}).get('railway') == 'rail' and not e.get('tags', {}).get('service')
        and any(n in e.get('tags', {}).get('name', '') for n in ('Duri', 'Bandara Soekarno-Hatta')))]
    ways, stations = parse_overpass({'elements': elements}, ('rail',))
    airport = [s for s in stations if s.name == 'Bandara Soekarno Hatta']
    if len(airport) != 1:
        raise ValueError('Missing unique airport rail station')
    station = airport[0]
    graph = RailGraph([dense_way(w) for w in ways], tolerance_m=15)
    a, da = graph.nearest_node(*batu_point)
    b, db = graph.nearest_node(station.lon, station.lat)
    if max(da, db) > 30:
        raise ValueError('Airport rail connection is not close enough to mapped track')
    path = graph.shortest_path(a,b)
    if len(path) != len(set(path)):
        raise ValueError('Loop in airport rail geometry')
    points = [graph.coords[i] for i in path]
    length = build_cumulative_distances(points)[-1]
    if not 9_000 <= length <= 14_000:
        raise ValueError('Unexpected airport branch length')
    return points, {'stop_id':'KRL:BST','name':'Bandara Soekarno-Hatta','lon':station.lon,'lat':station.lat,'default_dwell_s':0}, max(da,db)


def build_pattern(base: dict, codes: tuple[str,...], branch: list) -> tuple[dict,float]:
    direction = int(codes[0] == 'BST')
    coords, indices = [], [0]
    max_join = 0.0
    for a,b in zip(codes,codes[1:]):
        if b == 'BST':
            points = offset_polyline_m(branch,2.25)
        elif a == 'BST':
            points = offset_polyline_m(branch[::-1],2.25)
        else:
            points = segment(base,a,b)
        if coords:
            gap = haversine_m(coords[-1],points[0]); max_join = max(max_join,gap)
            if gap > 60:
                raise ValueError(f'Rail path discontinuity at {a}: {gap:.1f} m')
            if gap < .001:
                points = points[1:]
        coords.extend(points)
        indices.append(len(coords)-1)
    cum = build_cumulative_distances(coords)
    if not all(a < b for a,b in zip(indices,indices[1:])):
        raise ValueError('Duplicated station anchor')
    return {'pattern_id':f'{ROUTE}:{codes[0]}:{codes[-1]}', 'route_id':ROUTE,'direction_id':direction,
            'coords':coords,'cum_dist_m':cum,'total_length_m':cum[-1], 'max_estimated_speed_mps':MAX_ESTIMATED_SPEED_MPS,
            'stops':[{'stop_seq':i,'stop_id':'KRL:'+code,'stop_dist_m':cum[j], 'dwell_sec':0}
                     for i,(code,j) in enumerate(zip(codes,indices))]}, max_join


def build_overlay(base: dict, geometry_base: dict, snapshot: dict, capture: date, digest: str, payload: dict) -> tuple[dict,dict]:
    if any(r['route_id'] == ROUTE for r in base['routes']):
        raise ValueError('Choose a base without an airport overlay')
    day = capture.isoformat()
    if (snapshot.get('source') != 'KCI public timetable (manual HAR export)'
            or snapshot.get('source_url') != 'https://www.kci.id/' or snapshot.get('timezone') != 'Asia/Jakarta'
            or snapshot.get('schema_version') != 1):
        raise ValueError('Unexpected KCI source format')
    capture_data = snapshot['records_by_capture_date'][day]
    if not capture_data.get('observed_at') or any(ts[:10] != day for ts in capture_data['observed_at']):
        raise ValueError('KCI capture date evidence disagrees')
    board = base.get('kci_departures')
    if not board or board.get('capture_date') != day:
        raise ValueError('Base must contain the same dated KCI departure board')
    entries = capture_data['itineraries']
    selected = [(tid,e['rows'],passenger_rows(e['rows'])) for tid,e in entries.items() if e['rows'][0]['ka_name']==LINE]
    if not selected:
        raise ValueError('No Basoetta itineraries captured')
    branch, airport, max_snap = branch_geometry(payload,segment(geometry_base,'RW','BPR')[-1])
    route = {'route_id':ROUTE,'operator_code':'KCI','short_name':'A','long_name':'Commuter Line Basoetta',
             'mode_category':'rail','traffic_weight':0.0,'color_hex':'#262262'}
    route.update(route_metadata({**route,'schedule_provenance':'kci_snapshot_unverified',
        'source_label':'Jadwal KCI Basoetta (cakupan parsial; tanggal layanan belum terverifikasi)',
        'source_url':'https://www.kci.id/','source_retrieved_at':day,'source_effective_from':day,
        'source_effective_until':day,'source_sha256':digest}))
    names = {s['stop_id']:s['name'] for s in base['stops']}; names[airport['stop_id']] = airport['name']
    patterns, trips, times = {}, [], []
    counts = Counter(); omitted=0; max_join=0.0
    for tid, original, rows in selected:
        codes = tuple(r['station_id'] for r in rows)
        if codes not in patterns:
            patterns[codes], join = build_pattern(geometry_base,codes,branch); max_join = max(max_join,join)
        p = patterns[codes]
        anchors = service_seconds(rows)
        arrivals = estimate_arrivals(anchors,[s['stop_dist_m'] for s in p['stops']])
        trip_id = f'kci:{day}:{tid}'
        if any(t['trip_id']==trip_id for t in base['trips']):
            raise ValueError(f'Duplicate KCI itinerary: {tid}')
        trips.append({'trip_id':trip_id,'route_id':ROUTE,'pattern_id':p['pattern_id'], 'service_date':day,
                      'service_mask':1 << capture.weekday(),'start_sec':anchors[0],'end_sec':anchors[-1],
                      'train_number':tid,'headsign':names['KRL:'+codes[-1]],'car_count_verified':False})
        times.extend({'trip_id':trip_id,'stop_seq':i,'arrival_sec':arr,'departure_sec':dep}
                     for i,(arr,dep) in enumerate(zip(arrivals,anchors)))
        counts[codes[0]+'-'+codes[-1]] += 1; omitted += len(original)-len(rows)
    overlay = audited_schedule_data({**base,'routes':[*base['routes'],route],'stops':[*base['stops'],airport],
        'patterns':[*base['patterns'],*patterns.values()],'trips':[*base['trips'],*trips], 'stop_times':[*base['stop_times'],*times]})
    overlay['schedule_audit']='trusted_only'
    if len(ScheduleIndex(overlay,trusted_only=True).templates)!=len(overlay['trips']):
        raise ValueError('ScheduleIndex omitted trips')
    return overlay,{'trips':len(trips),'passenger_time_anchors':len(times),'pass_through_anchors_not_displayed':omitted,
                    'by_direction':dict(counts),'airport_branch_length_m':round(build_cumulative_distances(branch)[-1],1),
                    'max_branch_snap_m':round(max_snap,1),'max_station_join_m':round(max_join,1),
                    'notice':'Only captured trips, incomplete reverse coverage, no pass-through boarding times.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot',type=Path); parser.add_argument('--date',required=True,type=date.fromisoformat)
    parser.add_argument('--base',type=Path,required=True); parser.add_argument('--geometry-base',type=Path,required=True)
    parser.add_argument('--branch',type=Path,required=True); parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--allow-partial',action='store_true'); args=parser.parse_args()
    if not args.allow_partial or args.output.exists() or args.base.resolve() in args.output.resolve().parents:
        parser.error('Accept partial coverage explicitly and choose separate new output directory')
    raw=args.snapshot.read_bytes(); base=load_snapshots(str(args.base)); board=load_kci_snapshot_board(args.base)
    if board is not None: base['kci_departures']=board
    overlay,report=build_overlay(base,load_snapshots(str(args.geometry_base)),json.loads(raw),args.date,hashlib.sha256(raw).hexdigest(),json.loads(args.branch.read_text(encoding='utf-8')))
    report['version']=write_snapshots(overlay,args.output,compress_brotli=False)
    print(json.dumps(report,indent=2))


if __name__=='__main__': main()
