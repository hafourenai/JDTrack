from datetime import date, datetime, timedelta

import pytest

from backend.database import import_data
from backend.schedule import route_metadata, vehicle_schedule
from backend.workers.transit_simulator import ScheduleIndex, WIB, step_trip, load_snapshots
from scripts.build_kci_overlay import build_overlay
from scripts.build_static_transit import write_snapshots

DAY = date(2026, 12, 31)


def fixture():
    def pattern(rid, pid):
        return {"route_id": rid, "pattern_id": pid, "direction_id": 0,
                "coords": [[106.8, -6.2], [106.81, -6.2]], "cum_dist_m": [0, 1100],
                "total_length_m": 1100, "stops": [{"stop_id": "KRL:A", "stop_dist_m": 0,
                 "stop_seq": 0, "dwell_sec": 0}, {"stop_id": "KRL:B", "stop_dist_m": 1100,
                 "stop_seq": 1, "dwell_sec": 0}]}
    routes = [{"route_id": rid, "mode_category": "rail"} for rid in ("KRL:BOGOR", "KRL:CIKARANG")]
    trips = [{"trip_id": t, "route_id": rid, "pattern_id": pid, "service_mask": 127,
              "start_sec": 37800, "end_sec": 38100} for t, rid, pid in
              (("old", "KRL:BOGOR", "pb"), ("other", "KRL:CIKARANG", "pc"))]
    base = {"routes": routes, "stops":[{"stop_id":"KRL:A","name":"A"},{"stop_id":"KRL:B","name":"B"}],
            "patterns":[pattern("KRL:BOGOR", "pb"), pattern("KRL:CIKARANG", "pc")],
            "trips":trips, "stop_times":[{"trip_id":t["trip_id"],"stop_seq":i,"arrival_sec":s,"departure_sec":s}
            for t in trips for i,s in enumerate((37800,38100))], "corridors":[], "corridor_map":[]}
    source = {"records_by_capture_date": {DAY.isoformat(): {"itineraries": {"123": {"rows": [
        {"station_id":"A","station_name":"A","ka_name":"COMMUTER LINE BOGOR","time_est":"10:30:00"},
        {"station_id":"B","station_name":"B","ka_name":"COMMUTER LINE BOGOR","time_est":"10:35:00"}]}}}}}
    return base, source


def test_overlay_preserves_other_line_and_does_not_repeat_weekly(tmp_path):
    base, source = fixture()
    overlay, report = build_overlay(base, source, DAY, "a"*64)
    assert report["replaced_routes"] == ["KRL:BOGOR"]
    assert report["untouched_trip_count"] == 1
    assert {t["trip_id"] for t in base["trips"]} == {"old", "other"}
    assert {t["trip_id"] for t in overlay["trips"]} == {"kci:2026-12-31:123", "other"}
    assert overlay["kci_departures"]["lines"]["bogor"]["A"][0]["time"] == "10:30:00"
    assert overlay["kci_departures"]["lines"]["bogor"]["B"] == []
    write_snapshots(overlay, tmp_path, compress_brotli=False)
    restored = load_snapshots(str(tmp_path))
    idx = ScheduleIndex(restored)
    today = datetime(2026,12,31,10,31,tzinfo=WIB)
    active = idx.due(today)
    assert {t.route_id for t in active} == {"KRL:BOGOR", "KRL:CIKARANG"}
    kci = next(t for t in active if t.route_id == "KRL:BOGOR")
    state = step_trip(kci, today, {})
    assert state is not None and state.is_estimated
    assert state.schedule_provenance == "kci_snapshot_unverified"
    assert state.train_number == "123"
    next_week = today + timedelta(days=7)
    assert [t.route_id for t in idx.due(next_week)] == ["KRL:CIKARANG"]
    with pytest.raises(ValueError, match="snapshot mode"):
        import_data("postgresql://invalid", overlay)


def test_snapshot_evidence_cannot_unlock_verified_service():
    base, source = fixture()
    overlay, _ = build_overlay(base, source, DAY, "b"*64)
    route = overlay["routes"][0]
    assert vehicle_schedule(route)["schedule_provenance"] == "kci_snapshot_unverified"
    with pytest.raises(ValueError, match="capture date"):
        route_metadata({**route, "source_effective_until": "2027-01-07"})


def test_fixed_trip_can_complete_after_midnight_but_cannot_recur():
    base, source = fixture()
    rows = source["records_by_capture_date"][DAY.isoformat()]["itineraries"]["123"]["rows"]
    rows[0]["time_est"], rows[1]["time_est"] = "23:58:00", "00:03:00"
    overlay, _ = build_overlay(base, source, DAY, "c"*64)
    idx = ScheduleIndex(overlay)
    after_midnight = datetime(2027,1,1,0,1,tzinfo=WIB)
    active = idx.due(after_midnight)
    assert len(active) == 1 and active[0].service_day == DAY
    assert idx.due(after_midnight + timedelta(days=7)) == []

def test_normal_api_and_websocket_match_same_overlay(tmp_path):
    from backend.api.main import create_app
    from backend.config import Settings
    from backend.cctv_registry import CctvRegistry
    from backend.store import MemoryStore
    from fastapi.testclient import TestClient

    base, source = fixture()
    overlay, _ = build_overlay(base, source, DAY, "d"*64)
    version = write_snapshots(overlay, tmp_path, compress_brotli=False)
    now = datetime(2026, 12, 31, 10, 31, tzinfo=WIB)
    states = [step_trip(t, now, {}) for t in ScheduleIndex(load_snapshots(str(tmp_path))).due(now)]
    store = MemoryStore()
    store.flush([s for s in states if s is not None])
    app = create_app(store, Settings(static_dir=tmp_path, cctv_mock_mode=True),
                     cctv_registry=CctvRegistry(providers={}, cameras={}))
    with TestClient(app) as client:
        meta = client.get("/api/meta").json()
        assert meta["static_version"] == version and meta["active_vehicles"] == 1
        patterns = client.get(f"/api/static/patterns-{version}.json").json()["patterns"]
        ids = {p["pattern_id"] for p in patterns}
        board = client.get("/api/openkrl/bogor/A").json()
        assert board["metadata"]["source"] == "kci_snapshot"
        assert board["departures"]["weekday"][0]["train_id"] == "123"
        with client.websocket_connect("/api/live") as ws:
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "feed"
            ws.send_json({"type": "view", "bbox": [106.7, -6.3, 106.9, -6.1], "zoom": 12})
            msg = ws.receive_json()
            assert msg["type"] == "snap"
            kci = next(v for v in msg["vehicles"] if v["schedule_provenance"] == "kci_snapshot_unverified")
            assert kci["train_number"] == "123"
            assert kci["pattern_id"] in ids and kci["is_estimated"]



def test_reviewed_next_day_start_is_not_moved_to_capture_date():
    base, source = fixture()
    rows = source["records_by_capture_date"][DAY.isoformat()]["itineraries"]["123"]["rows"]
    rows[0]["time_est"], rows[1]["time_est"] = "00:17:00", "00:27:00"
    normal, _ = build_overlay(base, source, DAY, "e"*64)
    ordinary = next(t for t in normal["trips"] if t.get("train_number") == "123")
    assert ordinary["start_sec"] == 1020

    overlay, report = build_overlay(base, source, DAY, "e"*64, next_day_ids=frozenset({"123"}))
    trip = next(t for t in overlay["trips"] if t.get("train_number") == "123")
    assert (trip["start_sec"], trip["end_sec"]) == (87420, 88020)
    assert overlay["kci_departures"]["lines"]["bogor"]["A"][0]["service_seconds"] == 87420
    assert report["next_day_train_ids"] == ["123"]
    idx = ScheduleIndex(overlay)
    assert idx.due(datetime(2026,12,31,0,18,tzinfo=WIB)) == []
    active = idx.due(datetime(2027,1,1,0,18,tzinfo=WIB))
    assert len(active) == 1 and active[0].service_day == DAY
    assert step_trip(active[0], datetime(2027,1,1,0,28,tzinfo=WIB), {}) is None
    assert idx.due(datetime(2027,1,8,0,18,tzinfo=WIB)) == []


def test_review_sidecar_requires_exact_snapshot_hash_and_known_early_train(tmp_path):
    import hashlib
    import json
    from scripts.kci_snapshot_pilot import reviewed_next_day_ids
    _, source = fixture()
    rows = source["records_by_capture_date"][DAY.isoformat()]["itineraries"]["123"]["rows"]
    rows[0]["time_est"], rows[1]["time_est"] = "00:17:00", "00:27:00"
    raw = json.dumps(source).encode()
    path = tmp_path / "snap.json"
    path.write_bytes(raw)
    assert reviewed_next_day_ids(path, DAY, source, raw) == frozenset()
    review = {"capture_date": DAY.isoformat(), "snapshot_sha256": hashlib.sha256(raw).hexdigest(),
              "sources": ["https://example.org/service-extension"], "next_day_train_ids": ["123"]}
    path.with_suffix(".service-days.json").write_text(json.dumps(review))
    assert reviewed_next_day_ids(path, DAY, source, raw) == frozenset({"123"})
    with pytest.raises(ValueError, match="mismatched"):
        reviewed_next_day_ids(path, DAY, source, raw + b" ")
    review["next_day_train_ids"] = ["not-captured"]
    path.with_suffix(".service-days.json").write_text(json.dumps(review))
    with pytest.raises(ValueError, match="Unknown"):
        reviewed_next_day_ids(path, DAY, source, raw)


def test_bounded_provenance_and_fixed_date_required():
    base, source=fixture()
    overlay,_=build_overlay(base,source,DAY,"a"*64)
    from backend.schedule import audited_schedule_data
    clean=audited_schedule_data(overlay)
    assert len(clean["trips"])==1 and len(clean["routes"])==len(overlay["routes"])
    assert len(clean["patterns"])==len(overlay["patterns"])
    assert len(clean["stop_times"])==2
    idx=ScheduleIndex(overlay,trusted_only=True)
    now=datetime(2026,12,31,10,31,tzinfo=WIB)
    assert len(idx.due(now))==1
    assert idx.due(now+timedelta(days=7))==[]
    assert len(overlay["trips"])==2
