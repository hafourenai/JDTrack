from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from backend.workers.transit_simulator import ScheduleIndex, WIB
from scripts.kci_web_preview import create_preview_app
from scripts.mrt_schedule_audit import SOURCE, STATIONS, stamp
from scripts.mrt_schedule_pilot import build_pilot


def fixture():
    stations = []
    stops = []
    codes = list(STATIONS)
    for i, (code, slug) in enumerate(STATIONS.items()):
        schedule = {'start':'Lebak Bulus', 'end':'Bundaran HI'}
        for group in ('weekdays', 'weekends'):
            schedule[group+'End'] = stamp(36000 + i*120) if i != 12 else ''
            schedule[group+'Start'] = stamp(36000 + (12-i)*120) if i != 0 else ''
        stations.append(dict(code=code, slug=slug, name=code, schedule=schedule))
        stops.append(dict(stop_id='MRT:'+code, name=code, lon=106.8+i*.009, lat=-6.2))
    patterns = []
    for direction, selected in enumerate((stops, stops[::-1])):
        coords = [[s['lon'], s['lat']] for s in selected]
        distances = [i*1000 for i in range(13)]
        patterns.append(dict(pattern_id=f'MRT:NS:d{direction}', route_id='MRT:NS', direction_id=direction,
                             coords=coords, cum_dist_m=distances, total_length_m=distances[-1],
                             stops=[dict(stop_id=s['stop_id'], stop_seq=i, stop_dist_m=distances[i], dwell_sec=0)
                                    for i,s in enumerate(selected)]))
    return dict(source=SOURCE, retrieved_at_wib='2026-12-31T08:00:00+07:00', stations=stations), dict(
        routes=[dict(route_id='MRT:NS', mode_category='rail')], patterns=patterns, stops=stops)


def test_mrt_pilot_preserves_departures_and_fails_closed_for_publication():
    source, base = fixture()
    day = date(2027,1,2)
    data, report = build_pilot(source, base, 'weekends', day)
    assert report['trips'] == 2 and report['source_departure_anchors'] == 24
    assert all(len(p['stops']) == 12 for p in data['patterns'])
    assert all(t['end_sec'] == 36000+11*120 for t in data['trips'])
    assert all(t.get('train_number') is None for t in data['trips'])
    assert not ScheduleIndex(data, trusted_only=True).templates
    now = datetime(2027,1,2,10,1,tzinfo=WIB)
    index = ScheduleIndex(data)
    assert len(index.due(now)) == 2
    assert index.due(now+timedelta(days=7)) == []
    with TestClient(create_preview_app(data, now)) as client:
        with client.websocket_connect('/api/live') as ws:
            ws.receive_json(); ws.receive_json()
            ws.send_json({'type':'view','bbox':[106.7,-6.3,107,-6.1],'zoom':12})
            states = ws.receive_json()['vehicles']
            assert len(states) == 2 and all(s['is_estimated'] and s['schedule_provenance']=='synthetic_estimate' for s in states)
