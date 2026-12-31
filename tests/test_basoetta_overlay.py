from copy import deepcopy
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.cctv_registry import CctvRegistry
from backend.config import Settings
from backend.store import MemoryStore
from backend.workers.transit_simulator import ScheduleIndex, WIB, step_trip
from scripts import build_basoetta_overlay as overlay
from scripts.build_static_transit import write_snapshots
from scripts.mrt_schedule_audit import stamp


def fixture(monkeypatch):
    codes = list(overlay.PASSENGER)
    coords = [(106.8+i*.009,-6.2) for i in range(len(codes))]
    stops = [dict(stop_id='KRL:'+c,name=c,lon=x,lat=y,default_dwell_s=30) for c,(x,y) in zip(codes[:-1],coords)]
    pattern = dict(pattern_id='p',route_id='KRL:BOGOR',direction_id=0,coords=coords[:-1],cum_dist_m=[1000*i for i in range(7)],
                   total_length_m=6000,stops=[dict(stop_id=s['stop_id'],stop_dist_m=1000*i,stop_seq=i,dwell_sec=30) for i,s in enumerate(stops)])
    base = dict(stops=stops, routes=[], patterns=[], trips=[], stop_times=[], corridors=[], corridor_map=[],
                kci_departures=dict(source='kci_snapshot',capture_date='2026-12-31',partial=True,lines={}))
    geometry = dict(patterns=[pattern])
    branch = [coords[-2],coords[-1]]
    monkeypatch.setattr(overlay,'branch_geometry',lambda *_:(branch,dict(stop_id='KRL:BST',name='BST',lon=coords[-1][0],lat=coords[-1][1],default_dwell_s=0),0))
    rows = [dict(station_id=c,station_name=c,ka_name=overlay.LINE,time_est=stamp(36000+i*240)) for i,c in enumerate(codes)]
    rows.insert(3,dict(station_id='SUD',station_name='Sudirman',ka_name=overlay.LINE,time_est=stamp(36000+2*240+120)))
    rows[4]['station_id']='SUDB'
    snapshot = dict(source='KCI public timetable (manual HAR export)',source_url='https://www.kci.id/',timezone='Asia/Jakarta',schema_version=1,
                    records_by_capture_date={'2026-12-31':dict(observed_at=['2026-12-31T10:00:00+07:00'],itineraries={'123':dict(rows=rows)})})
    return base,geometry,snapshot,rows


def test_passenger_rows_ignore_through_station_and_reject_incomplete(monkeypatch):
    _,_,_,rows=fixture(monkeypatch)
    kept=overlay.passenger_rows(rows)
    assert tuple(r['station_id'] for r in kept)==overlay.PASSENGER
    assert kept[3]['time_est']==rows[4]['time_est']
    missing=[r for r in rows if r['station_id']!='RW']
    with pytest.raises(ValueError,match='passenger stop'):
        overlay.passenger_rows(missing)


def test_airport_overlay_is_dated_partial_and_uses_normal_trip_api(monkeypatch,tmp_path):
    base,geometry,snapshot,_=fixture(monkeypatch)
    day=date(2026,12,31)
    data,report=overlay.build_overlay(base,geometry,snapshot,day,'a'*64,{})
    assert report['trips']==1 and report['passenger_time_anchors']==8 and report['pass_through_anchors_not_displayed']==1
    assert data['kci_departures']==base['kci_departures'] and base['trips']==[]
    assert data['trips'][0]['train_number']=='123' and not data['trips'][0]['car_count_verified']
    index=ScheduleIndex(data,trusted_only=True)
    now=datetime(2026,12,31,10,1,tzinfo=WIB)
    states=[step_trip(t,now,{}) for t in index.due(now)]
    assert len(states)==1 and states[0].is_estimated
    assert index.due(now+timedelta(days=1))==[]
    write_snapshots(data,tmp_path,compress_brotli=False)
    store=MemoryStore(); store.flush(states)
    app=create_app(store,Settings(static_dir=tmp_path,cctv_mock_mode=True),cctv_registry=CctvRegistry(providers={},cameras={}))
    with TestClient(app) as client:
        item=client.get('/api/kci/trip',params={'vehicle_id':states[0].vehicle_id}).json()
        assert item['route_id']==overlay.ROUTE and item['partial'] is True
        assert len(item['stops'])==8 and all(s['stop_id']!='KRL:SUD' for s in item['stops'])
        assert item['stops'][3]['source_seconds']==36000+3*240
    bad=deepcopy(snapshot); bad['records_by_capture_date']['2026-12-31']['observed_at']=['2027-01-01T10:00:00+07:00']
    with pytest.raises(ValueError,match='capture date'):
        overlay.build_overlay(base,geometry,bad,day,'a'*64,{})
