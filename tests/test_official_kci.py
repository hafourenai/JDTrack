from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend.api.openkrl import create_openkrl_router, load_kci_snapshot_board
from backend.schedule import planned_day_allowed, trusted_vehicle_state
from backend.workers.transit_simulator import ScheduleIndex, WIB, load_snapshots, step_trip
from scripts.build_official_kci import build, read_rows
from scripts.build_static_transit import write_snapshots


def test_reviewed_source():
    rows = read_rows()
    assert len(rows) == 1257
    assert sum(len(t["stops"]) for t in rows) == 19823
    assert sum(s["time"] is None for t in rows for s in t["stops"]) == 407
    assert sum(t["stops"][-1]["service_seconds"] >= 86400 for t in rows) == 24
    assert sum("continues_as" in t for t in rows) == 91
    assert sum(len(t["train_numbers"]) > 1 for t in rows) == 159


BASE = Path("data/static-kci/2026-12-31-gapeka-fallback")


@pytest.mark.skipif(not BASE.exists(), reason="Requires local reviewed geometry bundle")
def test_official_end_to_end(tmp_path):
    base = load_snapshots(str(BASE))
    base["kci_departures"] = load_kci_snapshot_board(BASE)
    sat, sun, monday, holiday, weekday = [date(2027,1,d) for d in range(2,7)]
    for invalid in (set(), {monday, holiday}):
        with pytest.raises(ValueError, match="reviewed KCI calendar"):
            build(base,sat,date(2027,1,7),invalid)
    data = build(base,sat,date(2027,1,7),{holiday})
    plans = [t for t in data["trips"] if "kci_row" in t]
    assert len(plans) == 1243
    assert not any(t["route_id"] == "KRL:MERAK" for t in plans)
    for day, expected in [(sat,1208),(sun,1208),(monday,1243),(holiday,1208),(weekday,1243)]:
        for t in plans:
            restricted = t["kci_row"]["calendar"] == "weekday_except_national_holidays"
            allowed = planned_day_allowed({"route_id":t["route_id"]},t,day,set())
            assert allowed == (not restricted or day in (monday,weekday))
        assert sum(planned_day_allowed({"route_id":t["route_id"]},t,day,set()) for t in plans) == expected
    trip = plans[0]
    route = {"route_id":trip["route_id"]}
    forged = {**trip, "gapeka_plan":{**trip["gapeka_plan"], "source_sha256":"a"*64}}
    assert not planned_day_allowed(route,forged,weekday,set())
    assert not planned_day_allowed(route,{**trip,"service_mask":0},weekday,set())
    assert not planned_day_allowed(route,trip,weekday,{(weekday,trip["route_id"])})
    assert planned_day_allowed(route,trip,weekday,{(weekday,"KRL:TANGERANG")})
    index = ScheduleIndex(data,trusted_only=True)
    now = datetime(2027,1,6,0,2,tzinfo=WIB)
    active = index.due(now)
    assert any(t.service_day == holiday for t in active)
    for t in active:
        state = step_trip(t,now,{})
        assert trusted_vehicle_state(state)
        assert state.schedule_source_label == "Jadwal resmi KCI"
    from backend.workers.transit_simulator import motion_details
    for train, hour, minute, until in [("1181",6,50,25260),("1183",7,4,25560)]:
        clock = datetime(2027,1,6,hour,minute,tzinfo=WIB)
        vehicle = next(v for v in ScheduleIndex(data,trusted_only=True).due(clock) if v.train_number == train)
        motion = motion_details(vehicle)
        assert motion.status == "STOPPED_AT" and motion.prev_stop_name == "Depok"
        assert vehicle.departures[vehicle.pattern.stop_names.index("Depok")] == until
        vehicle.progress_sec = until - vehicle.start_sec + 1
        assert motion_details(vehicle).status == "IN_TRANSIT"
    assert all(a[i-1] <= d[i-1] < a[i] <= d[i] for t,p,w,m,a,d in index.templates
               if t.get("kci_row") for i in range(1,len(a)))
    write_snapshots(data,tmp_path,compress_brotli=False)
    app = FastAPI()
    app.include_router(create_openkrl_router(tmp_path,allow_archived=False))
    client = TestClient(app)
    def details(line,num):
        result = client.get("/api/gapeka/trip",params={"vehicle_id":f"{weekday}:gapeka:{line}:{num}"})
        assert result.status_code == 200
        return result.json()
    assert details("BOGOR","1181")["stops"][0]["estimated_ready_seconds"] == 24600
    cw = details("BOGOR","1302")["stops"][9]
    assert cw["arrival_seconds"] is None and cw["estimated_arrival_seconds"] == 57990
    assert cw["departure_seconds"] == 58020 and not cw["time_estimated"]
    assert details("CIKARANG","5505/5506")["continues_as"] == "5506"
    assert details("CIKARANG","5506")["previous_train"] == "5505"
    assert details("TANGERANG","2115")["continues_as"] == "5776"
    assert details("TANGERANG","2124")["stops"][-1]["arrival_seconds"] == 87360
    assert details("CIKARANG","5701")["stops"][0]["stop_id"] == "KRL:SUD"
    assert details("CIKARANG","5004")["stops"][0]["stop_id"] == "KRL:MTR"
    assert not any(s["stop_id"]=="KRL:GMR" for s in details("BOGOR","1125")["stops"])
    for line,station in zip(("bogor","cikarang","tangerang","rangkasbitung","tanjungpriuk","basoetta"),
                            ("DP","MTM","TTI","CCY","JAKK","BST")):
        result = client.get(f"/api/openkrl/{line}/{station}?service_date={weekday}").json()
        assert result["metadata"]["source_label"] == "Jadwal resmi KCI"
        assert result["departures"]["weekday"]
    assert client.get("/api/openkrl/bogor/DP?service_date=2026-12-31").json()["metadata"]["source"] == "kci_snapshot"

def test_runtime_dwell_limits():
    from backend.kci_timing import kci_calls
    from backend.schedule import KCI_SHA, KCI_LABEL, KCI_URI
    t = dict(kci_row={"line":"BOGOR"}, route_id="KRL:BOGOR", train_number="example",
             gapeka_plan=dict(source_sha256=KCI_SHA, source_label=KCI_LABEL,
                              source_url=KCI_URI, source_retrieved_at="2027-01-02"))
    refs = [dict(stop_id="KRL:"+code, stop_dist_m=x)
            for code,x in [("CTA",0),("DP",5176),("JAKK",38000)]]
    def calls(dep, **extra):
        rows = [dict(arrival_sec=x, departure_sec=x) for x in (26040,dep,30000)]
        rows[1].update(extra)
        return kci_calls(t, rows, refs)
    assert calls(26400)[1]["arrival_sec"] == 26280  # illustrative 07:20
    assert calls(26400)[2]["arrival_sec"] == 30000
    assert calls(26280)[1]["arrival_sec"] == 26280
    assert calls(26400, arrival_sec=26375)[1]["arrival_sec"] == 26375
    assert calls(26400, arrival_explicit=True)[1]["arrival_sec"] == 26400
    rows = [dict(arrival_sec=x, departure_sec=x) for x in (86220,86580,90000)]
    assert kci_calls(t, rows, refs)[1]["arrival_sec"] == 86460
    t.update(train_number="1181", kci_row={"previous_route":"KRL:BOGOR"})
    assert "staging_sec" not in kci_calls(t, [dict(arrival_sec=25260, departure_sec=25260), rows[-1]], refs[1:])
