from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.cctv_registry import CctvRegistry
from backend.config import Settings
from backend.schedule import route_metadata, trusted_vehicle_state
from backend.store import MemoryStore
from backend.workers.transit_simulator import ScheduleIndex, WIB, step_trip
from scripts.build_static_transit import write_snapshots
from scripts.lrtj_schedule_overlay import CODES, SOURCE, audit, build_overlay, clock


def fixture():
    stations = [dict(code=c, name=c, id=c) for c in CODES]
    def row(order, start):
        def hms(t):
            return f'{t // 3600 % 24:02}:{t // 60 % 60:02}'
        stops = [dict(code=c, name=c, id=c, is_start=i == 0, is_end=i == 10,
                      arrival_at=hms(start + 120*i) if i else None,
                      start_at=hms(start + 120*i) if i < 10 else None)
                 for i, c in enumerate(order)]
        return dict(time_at=hms(start), arrival_at=hms(start+1200), src_code=order[0], dst_code=order[-1], stop_detail=stops)
    directions = [dict(origin=order[0], destination=order[-1], response_sha256='a'*64,
                       rows=[row(order, clock('00:10')), row(order, clock('10:00')), row(order, clock('23:50'))])
                  for order in (CODES, CODES[::-1])]
    snapshot = dict(source=SOURCE, retrieved_at_wib='2026-12-31T16:00:00+07:00', stations=stations, directions=directions)
    nodes = [dict(type='node', id=i+1, lon=106.8+i*.01, lat=-6.2,
                  tags=dict(railway='station', network='LRT Jakarta', name=c)) for i,c in enumerate(CODES)]
    way = dict(type='way', id=100, nodes=list(range(1,12)), tags=dict(railway='light_rail', operator='LRT Jakarta'))
    geometry = [{'elements': nodes+[way]}]
    base = dict(routes=[dict(route_id='LRTJ:S', mode_category='rail'), dict(route_id='KRL:BOGOR', mode_category='rail')],
                stops=[], patterns=[], trips=[], stop_times=[], corridors=[], corridor_map=[])
    return base, snapshot, geometry


def test_all_source_anchors_preserved_and_malformed_rejected():
    _, snapshot, _ = fixture()
    day, eligible, omitted = audit(snapshot)
    assert day.isoformat() == '2026-12-31' and len(eligible) == 4 and omitted == 2
    assert eligible[1][2][-1][0] == clock('00:10') + 86400
    bad = deepcopy(snapshot)
    bad['directions'][0]['rows'][0]['stop_detail'][3]['start_at'] = '00:01'
    with pytest.raises(ValueError, match='Nonmonotonic'):
        audit(bad)
    bad = deepcopy(snapshot)
    bad['directions'][1]['rows'][0]['stop_detail'].pop(5)
    with pytest.raises(ValueError, match='stop order'):
        audit(bad)


def test_dated_overlay_api_and_websocket(tmp_path):
    base, snapshot, geometry = fixture()
    overlay, report = build_overlay(base, snapshot, 'b'*64, geometry)
    assert report['trips'] == 4 and report['source_stop_rows'] == 44
    assert report['after_midnight_continuations'] == 2
    assert len(overlay['patterns']) == 2 and all(len(p['stops']) == 11 for p in overlay['patterns'])
    assert len(base['trips']) == 0 and overlay['routes'][1] == base['routes'][1]
    route = overlay['routes'][0]
    with pytest.raises(ValueError, match='capture date'):
        route_metadata({**route, 'source_effective_until': '2027-01-01'})
    version = write_snapshots(overlay, tmp_path, compress_brotli=False)
    index = ScheduleIndex(overlay, trusted_only=True)
    now = datetime(2026,12,31,10,1,tzinfo=WIB)
    states = [step_trip(t, now, {}) for t in index.due(now)]
    assert len(states) == 2 and all(trusted_vehicle_state(s) and s.is_estimated for s in states)
    assert all(s.train_number is None for s in states)
    assert len(index.due(now.replace(day=31,hour=23,minute=55))) == 2
    # New process after midnight can resume the late dated trip, but no new starts next day.
    assert len(ScheduleIndex(overlay, trusted_only=True).due(datetime(2027,1,1,0,5,tzinfo=WIB))) == 2
    assert ScheduleIndex(overlay, trusted_only=True).due(now+timedelta(days=1)) == []
    store = MemoryStore(); store.flush(states)
    app = create_app(store, Settings(static_dir=tmp_path,cctv_mock_mode=True), cctv_registry=CctvRegistry(providers={},cameras={}))
    with TestClient(app) as client:
        assert client.get('/api/meta').json()['static_version'] == version
        vid = states[0].vehicle_id
        row = client.get('/api/lrtj/trip', params={'vehicle_id':vid}).json()
        assert row['vehicle_id'] == vid and row['source'] == 'lrtj_snapshot'
        assert row['stops'][0]['source_arrival_seconds'] is None
        assert row['stops'][0]['source_departure_seconds'] == clock('10:00')
        assert row['stops'][-1]['source_arrival_seconds'] == clock('10:20')
        assert row['stops'][-1]['source_departure_seconds'] is None
        assert client.get('/api/lrtj/trip', params={'vehicle_id':'bad'}).status_code == 404
        with client.websocket_connect('/api/live') as ws:
            ws.receive_json(); ws.receive_json()
            ws.send_json({'type':'view','bbox':[106.7,-6.3,107,-6.1],'zoom':12})
            assert len(ws.receive_json()['vehicles']) == 2
