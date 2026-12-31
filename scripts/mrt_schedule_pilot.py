"""Offline-only MRT movement preview between published departure anchors.

Date is a hypothetical replay clock, not certified operator service. No terminal
arrival extrapolation, train numbers, recurrence, production bundle or DB writes.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path

from backend.workers.transit_simulator import ScheduleIndex, WIB, load_snapshots, step_trip
from scripts.kci_snapshot_pilot import ROOT, estimate_arrivals, validate_pilot, MAX_ESTIMATED_SPEED_MPS
from scripts.mrt_schedule_audit import SOURCE, STATIONS, audit, departure_list, match_departures

ROUTE = 'MRT:NS'


def build_pilot(source: dict, base: dict, day_type: str, replay_day: date) -> tuple[dict, dict]:
    audit(source)
    if day_type not in ('weekdays', 'weekends'):
        raise ValueError('Choose the operator timetable group explicitly')
    stations = {r['code']: r for r in source['stations']}
    base_route = next(r for r in base['routes'] if r['route_id'] == ROUTE)
    route = {**base_route, 'schedule_provenance': 'synthetic_estimate', 'source_label':
             'Pratinjau MRT: keberangkatan reguler; tanggal layanan belum terverifikasi',
             'source_url': SOURCE, 'source_retrieved_at': source['retrieved_at_wib'][:10], 'traffic_weight': 0.0}
    base_patterns = [p for p in base['patterns'] if p['route_id'] == ROUTE]
    patterns, trips, times = {}, [], []
    skipped = Counter()
    count = Counter()
    for suffix, order in (('End', list(STATIONS)), ('Start', list(reversed(STATIONS)))):
        rows = [(code, departure_list(stations[code]['schedule'][day_type + suffix])) for code in order[:-1]]
        for i, chain in enumerate(match_departures(rows)):
            if len(chain) < 2:
                skipped['single_anchor'] += 1
                continue
            codes = ['MRT:' + dep.station for dep in chain]
            matches = []
            for p in base_patterns:
                seq = [s['stop_id'] for s in p['stops']]
                for offset in range(len(seq) - len(codes) + 1):
                    if seq[offset:offset + len(codes)] == codes:
                        matches.append((p, offset))
            if len(matches) != 1:
                raise ValueError('MRT anchors do not map uniquely onto real route geometry')
            p, offset = matches[0]
            stops = p['stops'][offset:offset+len(chain)]
            anchors = [dep.seconds for dep in chain]
            try:
                arrivals = estimate_arrivals(anchors, [s['stop_dist_m'] for s in stops])
            except ValueError:
                skipped['infeasible_anchor_interval'] += 1
                continue
            pid = f"{p['pattern_id']}:mrt-pilot:{offset}:{len(chain)}"
            patterns[pid] = {**p, 'pattern_id': pid, 'max_estimated_speed_mps': MAX_ESTIMATED_SPEED_MPS,
                             'stops': [{**s, 'stop_seq': j} for j, s in enumerate(stops)]}
            tid = f'mrt-pilot:{replay_day}:{day_type}:{suffix}:{i}'
            trips.append({'trip_id': tid, 'route_id': ROUTE, 'pattern_id': pid,
                          'service_date': replay_day.isoformat(), 'service_mask': 1 << replay_day.weekday(),
                          'start_sec': anchors[0], 'end_sec': anchors[-1],
                          'headsign': stations[chain[-1].station]['name'] + ' (batas data)', 'car_count_verified': False})
            for j, (arr, dep) in enumerate(zip(arrivals, anchors)):
                times.append({'trip_id': tid, 'stop_seq': j, 'arrival_sec': arr, 'departure_sec': dep})
            count[suffix] += 1
    data = {'routes': [route], 'patterns': list(patterns.values()),
            'stops': [{**s, 'name': stations[s['stop_id'].split(':')[1]]['name']}
                      for s in base['stops'] if s['stop_id'].startswith('MRT:')],
            'trips': trips, 'stop_times': times, 'corridor_map': [], 'corridors': []}
    if not trips:
        raise ValueError('No usable MRT anchored journeys')
    index = ScheduleIndex(data)
    if len(index.templates) != len(trips) or ScheduleIndex(data, trusted_only=True).templates:
        raise ValueError('Pilot must compile completely but not qualify for public schedule')
    return data, {'trips': len(trips), 'source_departure_anchors': len(times), 'by_direction': dict(count),
                  'skipped': dict(skipped), 'hypothetical_date': replay_day.isoformat(), 'day_type': day_type,
                  'notice': 'Regular timetable only; no certified service day or published terminal arrivals. '
                            'Motion stops at last published departure anchor. No production data changed.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--base', type=Path, default=ROOT / 'data/static')
    parser.add_argument('--group', choices=('weekdays','weekends'), required=True)
    parser.add_argument('--date', type=date.fromisoformat, required=True, help='Hypothetical replay day, not service evidence')
    parser.add_argument('--at', default='10:30')
    parser.add_argument('--serve', action='store_true', help='Run the isolated in-memory preview API')
    parser.add_argument('--port', type=int, default=8013)
    parser.add_argument('--frontend-port', type=int, default=3013)
    args = parser.parse_args()
    data, report = build_pilot(json.loads(args.snapshot.read_text(encoding='utf-8')), load_snapshots(str(args.base)), args.group, args.date)
    index = ScheduleIndex(data)
    report.update(validate_pilot(index))
    now = datetime.fromisoformat(f'{args.date}T{args.at}').replace(tzinfo=WIB)
    report['preview_active'] = len([s for t in index.due(now) if (s := step_trip(t, now, {})) is not None])
    print(json.dumps(report, indent=2), flush=True)
    if args.serve:
        import uvicorn
        from scripts.kci_web_preview import create_preview_app
        uvicorn.run(create_preview_app(data, now, args.frontend_port), host='127.0.0.1', port=args.port)


if __name__ == '__main__':
    main()
