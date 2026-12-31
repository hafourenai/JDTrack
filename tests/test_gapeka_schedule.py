from datetime import date
from collections import Counter
from copy import deepcopy
from backend.schedule import audited_schedule_data
from backend.workers.transit_simulator import ScheduleIndex
from scripts.gapeka_schedule_audit import extract_tables, SOURCE_SHA256, SOURCE_URL
from scripts.gapeka_schedule_pilot import build_pilot, merge_qa_bundle


def test_table_continuation_preserves_untimed_and_pass_through():
    pages = [(900, """
KA 1000 (Commuter Line Bogor) Lintas Pelayanan MRI - BOO
 1 Manggarai (MRI) 80 - 05:15:00
 2 Tebet (TEB) 80 Berh Sb
"""), (901, """
 3 Cawang (CW) 80 Ls -
 4 Bogor (BOO) - 06:21:00 -
KA 1001 (Commuter LineBogor) LintasPelayanan BOO - MRI
 1 Bogor (BOO) 80 - 07:00:00
 2 Manggarai (MRI) 0 08:00:00 -
""")]
    rows, rejected = extract_tables(pages)
    assert not rejected
    trip = rows["BOGOR:1000"]
    assert [r["kind"] for r in trip["rows"]] == ["stop_timed","stop_untimed","pass","stop_timed"]
    assert trip["rows"][-1]["page"] == 901
    assert trip["rows"][-1]["max_speed_kmh"] is None
    assert len(rows)==2


def test_parser_ignores_index_but_rejects_missing_terminal():
    rows, rejects = extract_tables([(900, """
KA 1600 (Commuter Line Rangkasbitung) Lintas Pelayanan SRP - RK
KA 1600 (Commuter Line Rangkasbitung) Lintas Pelayanan SRP - RK
1 Serpong (SRP) 70 - 04:00:00
3 Maja (MJ) 70 04:10:00 04:11:00
""")])
    assert not rows
    assert rejects[0]["reason"] == "incomplete row sequence"


def test_jis_wrapped_name_and_facultative():
    rows,rejects=extract_tables([(1310, """
KA 2203F (Commuter Line Tanjungpriuk) Lintas Pelayanan TPK - JAKK
1 Tanjungpriuk (TPK) 40 - 05:30:00
 Jakarta International Stadium
2 40 Berh Sb
 (JIS)
3 Jakarta Kota (JAKK) - 05:48:00 -
""")])
    assert not rejects
    trip=rows["TANJUNG_PRIUK:2203F"]
    assert trip["facultative"] and trip["rows"][1]["code"]=="JIS"


def fixture():
    table,_=extract_tables([(900, """
KA 1000 (Commuter Line Bogor) Lintas Pelayanan MRI - BOO
1 Manggarai (MRI) 80 - 05:15:00
2 Tebet (TEB) 80 Berh Sb
3 Cawang (CW) 80 Ls -
4 Bogor (BOO) 0 05:25:00 -
KA 1002F (Commuter Line Bogor) Lintas Pelayanan MRI - BOO
1 Manggarai (MRI) 80 - 05:15:00
2 Tebet (TEB) 80 Berh Sb
3 Cawang (CW) 80 Ls -
4 Bogor (BOO) 0 05:25:00 -
""")])
    names=["MRI","TEB","CW","BOO"]
    stops=[{"stop_id":"KRL:"+s,"name":s,"lon":106.8+i*.009,"lat":-6.1} for i,s in enumerate(names)]
    geometry={"routes":[{"route_id":"KRL:BOGOR","mode_category":"rail"}],
              "patterns":[{"pattern_id":"p","route_id":"KRL:BOGOR","direction_id":0,
                           "coords":[(s["lon"],s["lat"]) for s in stops],"cum_dist_m":[0,1000,2000,3000],
                           "stops":[{"stop_id":s["stop_id"],"stop_dist_m":i*1000,"stop_seq":i} for i,s in enumerate(stops)]}],
              "stops":stops,"trips":[],"stop_times":[],"corridor_map":[],"corridors":[]}
    return {"schema":"gapeka-planned-v1","source":SOURCE_URL,"source_sha256":SOURCE_SHA256,"trips":table},geometry


def test_pilot_uses_anchors_and_excludes_facultative():
    source,geometry=fixture()
    data,report=build_pilot(source,geometry,service_day=date(2027,1,2))
    assert report["counts"]=={"BOGOR":1}
    assert report["excluded"]=={"facultative; service not confirmed":1}
    assert [x["time_estimated"] for x in data["stop_times"]]==[False,True,False]
    assert data["stop_times"][0]["departure_sec"]==5*3600+15*60
    assert data["stop_times"][-1]["arrival_sec"]==5*3600+25*60
    assert [s["stop_id"] for s in data["patterns"][0]["stops"]]==["KRL:MRI","KRL:TEB","KRL:BOO"]
    assert len(ScheduleIndex(data).templates)==1
    assert audited_schedule_data(data)["trips"]==[]


def test_existing_dated_route_wins_and_preview_cannot_overwrite_it():
    source,geometry=fixture()
    actual={"trip_id":"kci:2027-01-02:1000","route_id":"KRL:BOGOR","service_date":"2027-01-02"}
    existing={**geometry,"trips":[actual]}
    original=deepcopy(existing)
    planned,report=build_pilot(source,geometry,existing=existing,service_day=date(2027,1,2))
    assert not planned["trips"]
    assert report["dated_snapshot_routes"]==["KRL:BOGOR"]
    result=merge_qa_bundle(existing,planned)
    assert existing==original and result["trips"]==[actual]
