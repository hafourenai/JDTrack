"""Capture and build a date-scoped LRT Jakarta overlay from operator timetables and OSM geometry."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import time

import httpx

from backend.api.openkrl import load_kci_snapshot_board
from backend.geometry import build_cumulative_distances, haversine_m, offset_polyline_m
from backend.schedule import audited_schedule_data, route_metadata
from backend.workers.transit_simulator import ScheduleIndex, load_snapshots
from scripts.build_static_transit import write_snapshots
from scripts.fetch_osm_rail import RailGraph, parse_overpass
from scripts.kci_snapshot_pilot import ROOT

SOURCE = 'https://www.lrtjakarta.co.id/schedule'
API = 'https://www.lrtjakarta.co.id/api/schedules/get'
ROUTE = 'LRTJ:S'
CODES = ('KPG', 'BVU', 'BVS', 'PUM', 'EQT', 'VEL', 'RWM', 'PKA', 'MAT', 'PKM', 'MGI')
WIB = timezone(timedelta(hours=7))
# Operator lists no service date ID. Do not assign isolated early-night starts
# to the capture day; retain only daytime departures and their own rollover.
DAY_START = 5 * 3600
MAX_SPEED_MPS = 100 / 3.6  # visual QA envelope, not the operator's speed limit


def clock(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise ValueError(f'Invalid LRT time: {value!r}')
    h, m = map(int, value.split(':'))
    return 3600 * h + 60 * m


def capture(output: Path) -> Path:
    start = datetime.now(WIB)
    page = httpx.get(SOURCE, timeout=25)
    page.raise_for_status()
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page.text)
    if not match:
        raise ValueError('Operator station list not found')
    stations = [{k: s[k] for k in ('id', 'code', 'name')}
                for s in json.loads(match.group(1))['props']['pageProps']['stations']]
    if tuple(s['code'] for s in stations) != CODES:
        raise ValueError('Operator station order changed')
    directions = []
    for a, b in ((stations[0], stations[-1]), (stations[-1], stations[0])):
        time.sleep(1.5)
        # This POST is the public timetable read used by the operator's route search.
        # Stop on errors; no credentials, cookies, retries or access bypass.
        response = httpx.post(API, json={'src_station_id': a['id'], 'dst_station_id': b['id']}, timeout=25)
        response.raise_for_status()
        rows = response.json()['data']
        directions.append({'origin': a['code'], 'destination': b['code'],
                           'response_sha256': hashlib.sha256(response.content).hexdigest(),
                           'rows': [{k: r[k] for k in ('time_at', 'arrival_at', 'src_code', 'dst_code', 'stop_detail')}
                                    for r in rows]})
    end = datetime.now(WIB)
    if start.date() != end.date():
        raise ValueError('Capture crossed civil dates')
    snapshot = {'source': SOURCE, 'retrieved_at_wib': end.isoformat(), 'stations': stations, 'directions': directions}
    audit(snapshot)
    raw = json.dumps(snapshot, ensure_ascii=False, indent=2).encode('utf-8')
    output.mkdir(parents=True, exist_ok=True)
    path = output / f'lrtj-official-{end.date()}-{hashlib.sha256(raw).hexdigest()[:16]}.json'
    path.write_bytes(raw)
    return path


def stop_times(row: dict, order: tuple[str, ...]) -> list[tuple[int | None, int | None]]:
    detail = row['stop_detail']
    if (tuple(s['code'] for s in detail) != order or row['src_code'] != order[0]
            or row['dst_code'] != order[-1]):
        raise ValueError('Unexpected LRT stop order')
    values = []
    previous = clock(row['time_at'])
    for i, stop in enumerate(detail):
        if bool(stop['is_start']) != (i == 0) or bool(stop['is_end']) != (i == len(detail) - 1):
            raise ValueError('Unexpected LRT terminal flag')
        arrival, departure = stop['arrival_at'], stop['start_at']
        if (arrival is None) != (i == 0) or (departure is None) != (i == len(detail) - 1):
            raise ValueError('Missing or unexpected source time')
        pair = []
        for raw in (arrival, departure):
            if raw is None:
                pair.append(None)
                continue
            value = clock(raw) + (previous // 86400) * 86400
            if value < previous and previous % 86400 >= 22 * 3600 and value % 86400 < 3 * 3600:
                value += 86400
            if value < previous:
                raise ValueError('Nonmonotonic LRT timetable')
            pair.append(value)
            previous = value
        if values and pair[0] <= values[-1][1]:
            raise ValueError('Nonpositive running time')
        values.append(tuple(pair))
    if values[0][1] != clock(row['time_at']) or values[-1][0] % 86400 != clock(row['arrival_at']):
        raise ValueError('Itinerary endpoints disagree with summary')
    return values


def audit(snapshot: dict) -> tuple[date, list[tuple[int, dict, list]], int]:
    if snapshot['source'] != SOURCE or tuple(s['code'] for s in snapshot['stations']) != CODES:
        raise ValueError('Unexpected source or incomplete station coverage')
    captured = datetime.fromisoformat(snapshot['retrieved_at_wib'])
    if captured.utcoffset() != timedelta(hours=7):
        raise ValueError('Capture timestamp must be WIB')
    if len(snapshot['directions']) != 2:
        raise ValueError('Both directions are required')
    eligible = []
    omitted = 0
    for direction, order in enumerate((CODES, tuple(reversed(CODES)))):
        group = snapshot['directions'][direction]
        if ((group['origin'], group['destination']) != (order[0], order[-1])
                or not re.fullmatch('[0-9a-f]{64}', group['response_sha256']) or not group['rows']):
            raise ValueError('Invalid direction evidence')
        seen = set()
        for row in group['rows']:
            times = stop_times(row, order)
            start = times[0][1]
            if start in seen:
                raise ValueError('Duplicate LRT departure')
            seen.add(start)
            if start < DAY_START:
                omitted += 1
                continue
            eligible.append((direction, row, times))
    if not eligible:
        raise ValueError('No eligible daytime departures')
    return captured.date(), eligible, omitted


def dense_way(way):
    out = [way[0]]
    for a, b in zip(way, way[1:]):
        n = max(1, math.ceil(haversine_m(a, b) / 15))
        out.extend((a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(1, n + 1))
    return out


def build_geometry(stations: list[dict], payloads: list[dict]) -> tuple[list[dict], list[dict], dict]:
    merged = {(e['type'], e['id']): e for payload in payloads for e in payload['elements']}
    def passenger_way(e):
        tags = e.get('tags', {})
        return (tags.get('railway') == 'light_rail' and not tags.get('service')
                and (tags.get('operator') in ('PT LRT Jakarta', 'LRT Jakarta')
                     or 'LRT Jakarta' in tags.get('name', '') or tags.get('usage') == 'main'))
    elements = [e for e in merged.values() if e['type'] != 'way' or passenger_way(e)]
    ways, _ = parse_overpass({'elements': elements}, ('light_rail',))
    graph = RailGraph([dense_way(w) for w in ways], tolerance_m=15)
    by_name = {e['tags']['name']: e for e in elements if e.get('tags', {}).get('network') == 'LRT Jakarta'
               and e.get('tags', {}).get('railway') == 'station'}
    snapped, stops, offsets = [], [], []
    for s in stations:
        osm = by_name[s['name']]
        nid, distance = graph.nearest_node(osm['lon'], osm['lat'])
        if distance > 40:
            raise ValueError(f"Station {s['name']} off mapped track by {distance:.1f} m")
        snapped.append(nid)
        offsets.append(distance)
        stops.append({'stop_id': 'LRTJ:' + s['code'], 'name': s['name'], 'lon': osm['lon'], 'lat': osm['lat'],
                      'default_dwell_s': 0})
    path = [snapped[0]]
    indices = [0]
    for a, b in zip(snapped, snapped[1:]):
        path.extend(graph.shortest_path(a, b)[1:])
        indices.append(len(path) - 1)
    if len(path) != len(set(path)) or len(set(indices)) != len(stops):
        raise ValueError('Loop or duplicated station in passenger path')
    coords = [graph.coords[i] for i in path]
    length = build_cumulative_distances(coords)[-1]
    if not 10_000 < length < 13_500:
        raise ValueError('Mapped path far from operator 12.2 km corridor')
    patterns = []
    for direction, line, ids, refs in ((0, coords, indices, stops),
                                      (1, coords[::-1], [len(coords)-1-i for i in indices[::-1]], stops[::-1])):
        # OSM centreline is real; small direction offset is map visualization only.
        line = offset_polyline_m(line, 2.25)
        cum = build_cumulative_distances(line)
        patterns.append({'pattern_id': f'{ROUTE}:official:d{direction}', 'route_id': ROUTE, 'direction_id': direction,
                         'coords': line, 'cum_dist_m': cum, 'total_length_m': cum[-1],
                         'max_estimated_speed_mps': MAX_SPEED_MPS,
                         'stops': [{'stop_seq': i, 'stop_id': s['stop_id'], 'stop_dist_m': cum[idx], 'dwell_sec': 0}
                                   for i, (idx, s) in enumerate(zip(ids, refs))]})
    return patterns, stops, {'length_m': round(length, 1), 'max_station_snap_m': round(max(offsets), 1)}


def build_overlay(base: dict, snapshot: dict, digest: str, geometry: list[dict]) -> tuple[dict, dict]:
    day, eligible, omitted = audit(snapshot)
    patterns, stops, report = build_geometry(snapshot['stations'], geometry)
    route = next(r for r in base['routes'] if r['route_id'] == ROUTE)
    captured = day.isoformat()
    route = {**route, **route_metadata({**route, 'schedule_provenance': 'lrtj_snapshot_unverified',
        'source_label': 'Jadwal LRT Jakarta (tanggal layanan belum terverifikasi)', 'source_url': SOURCE,
        'source_retrieved_at': captured, 'source_effective_from': captured, 'source_effective_until': captured,
        'source_sha256': digest}), 'long_name': 'LRT Jakarta Kelapa Gading – Manggarai', 'traffic_weight': 0.0}
    trips, times = [], []
    names = {s['code']: s['name'] for s in snapshot['stations']}
    for direction, row, anchors in eligible:
        start, end = anchors[0][1], anchors[-1][0]
        pid = patterns[direction]['pattern_id']
        distances = [s['stop_dist_m'] for s in patterns[direction]['stops']]
        for i, (a, b) in enumerate(zip(anchors, anchors[1:])):
            if (distances[i+1] - distances[i]) / (b[0] - a[1]) > MAX_SPEED_MPS:
                raise ValueError('LRT schedule exceeds the visual QA speed envelope')
        tid = f'lrtj:{captured}:d{direction}:{start}'
        trips.append({'trip_id': tid, 'route_id': ROUTE, 'pattern_id': pid, 'service_date': captured,
                      'service_mask': 1 << day.weekday(), 'start_sec': start, 'end_sec': end,
                      'headsign': names[row['dst_code']], 'train_number': None, 'car_count_verified': False})
        for i, (arr, dep) in enumerate(anchors):
            # The simulator needs a boundary at each terminal; source API returns
            # null instead of inventing boarding departure/arrival at endpoints.
            times.append({'trip_id': tid, 'stop_seq': i, 'arrival_sec': arr if arr is not None else dep,
                          'departure_sec': dep if dep is not None else arr})
    removed = {t['trip_id'] for t in base['trips'] if t['route_id'] == ROUTE}
    old_patterns = {p['pattern_id'] for p in base['patterns'] if p['route_id'] == ROUTE}
    overlay = {**base, 'routes': [route if r['route_id'] == ROUTE else r for r in base['routes']],
               'stops': [s for s in base['stops'] if not s['stop_id'].startswith('LRTJ:')] + stops,
               'patterns': [p for p in base['patterns'] if p['route_id'] != ROUTE] + patterns,
               'trips': [t for t in base['trips'] if t['route_id'] != ROUTE] + trips,
               'stop_times': [t for t in base['stop_times'] if t['trip_id'] not in removed] + times,
               'corridor_map': [c for c in base['corridor_map'] if c['pattern_id'] not in old_patterns]}
    overlay = audited_schedule_data(overlay)
    overlay['schedule_audit'] = 'trusted_only'
    index = ScheduleIndex(overlay, trusted_only=True)
    if len(index.templates) != len(overlay['trips']):
        raise ValueError('Simulator omitted trips')
    return overlay, {**report, 'capture_date': captured, 'trips': len(trips), 'source_stop_rows': len(times),
                     'early_starts_omitted': omitted, 'after_midnight_continuations': sum(t['end_sec'] >= 86400 for t in trips)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', action='store_true')
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--base', type=Path)
    parser.add_argument('--geometry', type=Path, nargs='+')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--allow-partial', action='store_true', help='Accept source day uncertainty for dated snapshot trial')
    args = parser.parse_args()
    if args.capture:
        print(capture(args.output))
        return
    if not all((args.snapshot, args.base, args.geometry, args.allow_partial)):
        parser.error('Building requires snapshot, base, geometry and --allow-partial')
    if args.output.exists() or args.base.resolve() in args.output.resolve().parents:
        parser.error('Choose a new separate output directory')
    raw = args.snapshot.read_bytes()
    base = load_snapshots(str(args.base))
    board = load_kci_snapshot_board(args.base)
    if board is not None:
        base['kci_departures'] = board
    overlay, report = build_overlay(base, json.loads(raw), hashlib.sha256(raw).hexdigest(),
                                    [json.loads(p.read_text(encoding='utf-8')) for p in args.geometry])
    version = write_snapshots(overlay, args.output, compress_brotli=False)
    print(json.dumps({**report, 'version': version, 'output': str(args.output)}, indent=2))


if __name__ == '__main__':
    main()
