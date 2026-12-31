from collections import defaultdict
import json
import re
from pathlib import Path

from backend.schedule import trusted_trip


def load_lrtj_trip_details(root: Path) -> dict:
    """Expose source-published LRT arrival/departure times from audited dated bundle."""
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('schedule_audit') != 'trusted_only':
        return {}
    version = manifest.get('version', '')
    if not re.fullmatch('[0-9a-f]{16}', version):
        return {}
    data = {}
    for group in ('core', 'patterns', 'rest'):
        filename = f'{group}-{version}.json'
        if manifest['files'].get(group) != filename:
            return {}
        data.update(json.loads((root / filename).read_text(encoding='utf-8')))
    routes = {r['route_id']: r for r in data['routes']}
    patterns = {p['pattern_id']: p for p in data['patterns']}
    names = {s['stop_id']: s['name'] for s in data['stops']}
    times = defaultdict(list)
    for row in data['stop_times']:
        times[row['trip_id']].append(row)
    result = {}
    for trip in data['trips']:
        route = routes.get(trip['route_id'], {})
        if route.get('schedule_provenance') != 'lrtj_snapshot_unverified' or not trusted_trip(route, trip):
            continue
        pid, tid = trip['pattern_id'], trip['trip_id']
        pattern = patterns.get(pid, {})
        refs = sorted(pattern.get('stops', []), key=lambda s: s['stop_seq'])
        rows = sorted(times[tid], key=lambda s: s['stop_seq'])
        if (pattern.get('route_id') != trip['route_id'] or len(rows) != 11
                or [s['stop_seq'] for s in refs] != [s['stop_seq'] for s in rows]
                or any(s['stop_id'] not in names for s in refs)):
            continue
        itinerary = [{'stop_id': ref['stop_id'], 'name': names[ref['stop_id']],
                      'source_arrival_seconds': row['arrival_sec'] if i else None,
                      'source_departure_seconds': row['departure_sec'] if i < len(rows)-1 else None}
                     for i, (ref, row) in enumerate(zip(refs, rows))]
        capture = trip['service_date']
        vehicle_id = f'{capture}:{tid}'
        result[vehicle_id] = {'vehicle_id': vehicle_id, 'route_id': trip['route_id'], 'capture_date': capture,
                              'source': 'lrtj_snapshot', 'partial': True, 'origin': itinerary[0]['name'],
                              'destination': itinerary[-1]['name'], 'stops': itinerary}
    return result
