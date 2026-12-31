from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.api.live import feed_summary
from backend.config import Settings
from backend.models import VehicleState
from backend.store import MemoryStore, grid_key
from scripts.build_static_transit import seed_jabodetabek, write_snapshots


def vehicle(lon: float = 106.81) -> VehicleState:
    return VehicleState(vehicle_id="v", route_id="r", pattern_id="p", lat=-6.20, lon=lon,
                        bearing=90, speed_mps=5, delay_sec=0, source="schedule_sim",
                        confidence=0.35, grid=grid_key(lon, -6.20), updated_at=datetime.now(timezone.utc))


def test_meta_static_and_socket(tmp_path: Path) -> None:
    version = write_snapshots(seed_jabodetabek(), tmp_path)
    store = MemoryStore()
    store.flush([vehicle()])
    app = create_app(store, Settings(static_dir=tmp_path, require_trusted_schedules=False))
    with TestClient(app) as client:
        meta = client.get("/api/meta").json()
        assert meta["static_version"] == version
        assert meta["counts_by_source"] == {"schedule_sim": 1}
        name = f"core-{version}.json"
        response = client.get("/api/static/" + name, headers={"Accept-Encoding": "gzip"})
        assert response.status_code == 200
        assert response.headers["content-encoding"] == "gzip"
        assert "immutable" in response.headers["cache-control"]
        assert client.get("/api/static/" + name, headers={"Accept-Encoding": "gzip",
                          "If-None-Match": response.headers["etag"]}).status_code == 304
        assert client.get("/api/static/manifest.json").status_code == 404
        with client.websocket_connect("/api/live") as ws:
            assert ws.receive_json()["type"] == "hello"
            feed = ws.receive_json()
            assert feed["type"] == "feed"
            assert feed["connected"] is False
            assert feed["stream_active"] is True
            assert meta["stream_active"] is True
            assert feed["counts_by_route"] == meta["counts_by_route"] == {"r": {"live": 0, "est": 1}}
            ws.send_json({"type": "view", "bbox": [106.8, -6.25, 106.85, -6.15], "zoom": 12})
            snap = ws.receive_json()
            assert snap["type"] == "snap" and snap["vehicles"][0]["vehicle_id"] == "v"
            state = snap["vehicles"][0]
            assert state["is_estimated"] and state["telemetry_status"] == "schedule_estimated"
            assert state["schedule_provenance"] == "synthetic_estimate"
            assert feed["counts_by_telemetry"]["schedule_estimated"] == 1
            store.flush([vehicle(106.82)])
            delta = ws.receive_json()
            assert delta["type"] == "delta" and delta["vehicles"][0]["lon"] == 106.82
            store.flush([vehicle(107)])
            assert ws.receive_json()["removed"] == ["v"]


def test_meta_reuses_only_counts_until_expiry(tmp_path, monkeypatch):
    store = MemoryStore()
    store.flush([vehicle()])
    clock = [10.0]
    monkeypatch.setattr("backend.api.main.monotonic", lambda: clock[0])
    reads = 0
    original = store.all_states

    def counted_states():
        nonlocal reads
        reads += 1
        return original()

    monkeypatch.setattr(store, "all_states", counted_states)
    with TestClient(create_app(store, Settings(static_dir=tmp_path, cctv_mock_mode=True, require_trusted_schedules=False))) as client:
        assert client.get("/api/meta").json()["stream_active"]
        store.set_feed_connected(True)
        monkeypatch.setattr(store, "stream_active", lambda: False)
        timestamp = datetime.now(timezone.utc).isoformat()
        store.set_sim_time(timestamp)
        clock[0] += 2.9
        for _ in range(9):
            meta = client.get("/api/meta").json()
            assert meta["connected"] and not meta["stream_active"]
            assert meta["server_time"] == timestamp
        assert reads == 1
        clock[0] += 0.1
        store.flush([vehicle().model_copy(update={"vehicle_id": "second"})])
        assert client.get("/api/meta").json()["active_vehicles"] == 2
        assert reads == 2


def test_route_counts_include_vehicles_outside_viewport() -> None:
    store = MemoryStore()
    store.flush([
        vehicle().model_copy(update={"vehicle_id": str(i), "route_id": "TJ:2B", "source": source})
        for i, source in enumerate(("live_gps", "crowd", "schedule_sim", "schedule_traffic_sim"))
    ])
    store.flush([vehicle(107).model_copy(update={"route_id": "KRL:BOGOR"})])
    summary = feed_summary(store)
    assert summary["active_vehicles"] == 5
    assert summary["counts_by_telemetry"] == {"live_gps": 1, "crowd_report": 1,
                                               "schedule_estimated": 2, "schedule_traffic_estimated": 1}
    assert summary["counts_by_route"] == {"TJ:2B": {"live": 2, "est": 2}, "KRL:BOGOR": {"live": 0, "est": 1}}
    assert len(store.snapshot((106.8, -6.25, 106.85, -6.15))) == 4


def test_stream_freshness_is_independent_of_upstream_heartbeat(monkeypatch) -> None:
    now = 1000.0
    monkeypatch.setattr("backend.store.time.time", lambda: now)
    store = MemoryStore()
    assert feed_summary(store)["stream_active"] is False
    state = vehicle().model_copy(update={"source": "schedule_traffic_sim"})
    store.flush([state])
    summary = feed_summary(store)
    assert summary["connected"] is False
    assert summary["stream_active"] is True
    assert summary["counts_by_source"] == {"schedule_traffic_sim": 1}
    store.set_feed_connected(True)
    now += 20
    assert store.flush([vehicle()]) == 0
    summary = feed_summary(store)
    assert summary["connected"] is True
    assert summary["stream_active"] is False
    assert summary["active_vehicles"] == 1
    now += 10
    assert feed_summary(store)["active_vehicles"] == 0
    store.flush([state.model_copy(update={"source": "live_gps"})])
    assert feed_summary(store)["stream_active"] is True


def test_invalid_view() -> None:
    with TestClient(create_app(MemoryStore())) as client:
        with client.websocket_connect("/api/live") as ws:
            ws.receive_json()
            ws.receive_json()
            ws.send_json({"type": "view", "bbox": [100, -7, 110, -6], "zoom": 12})
            assert ws.receive_json()["code"] == "invalid_view"


def test_cors_headers() -> None:
    with TestClient(create_app(MemoryStore())) as client:
        for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
            response = client.get("/api/meta", headers={"Origin": origin})
            assert response.status_code == 200
            assert response.headers.get("access-control-allow-origin") == origin
        disallowed = client.get("/api/meta", headers={"Origin": "https://evil.example"})
        assert disallowed.status_code == 200
        assert "access-control-allow-origin" not in disallowed.headers


def test_wildcard_cors_disables_credentials() -> None:
    settings = Settings(cors_origins="*", cors_origin_regex="", cctv_mock_mode=True)
    with TestClient(create_app(MemoryStore(), settings)) as client:
        response = client.get("/api/meta", headers={"Origin": "https://example.org"})
        assert response.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in response.headers


def test_cors_normalizes_literal_origins_and_warns_on_patterns(caplog) -> None:
    settings = Settings(
        cors_origins=r" https://jd-track-liart.vercel.app/ , ^https://example.org$, https://.*\.example.net ",
        cors_origin_regex="",
        cctv_mock_mode=True,
    )
    with TestClient(create_app(MemoryStore(), settings)) as client:
        origin = "https://jd-track-liart.vercel.app"
        response = client.get("/api/meta", headers={"Origin": origin})
        assert response.headers["access-control-allow-origin"] == origin
        for disallowed in ("https://example.org", "https://other.example.net"):
            response = client.get("/api/meta", headers={"Origin": disallowed})
            assert "access-control-allow-origin" not in response.headers
    assert sum("CORS_ORIGINS" in r.message and "CORS_ORIGIN_REGEX" in r.message
               for r in caplog.records if r.levelname == "WARNING") == 2

def test_overfull_kci_viewport_keeps_live_and_dated_rail(monkeypatch):
    from backend.api.live import limit_vehicle_states
    monkeypatch.setattr("backend.api.live.MAX_VEHICLES", 2)
    a = vehicle().model_copy(update={"vehicle_id": "a-bus"})
    b = vehicle().model_copy(update={"vehicle_id": "b-bus"})
    train = vehicle().model_copy(update={"vehicle_id": "z-kci", "schedule_provenance": "kci_snapshot_unverified"})
    live = vehicle().model_copy(update={"vehicle_id": "zz-live", "source": "live_gps"})
    assert [s.vehicle_id for s in limit_vehicle_states([a,b,train,live])] == ["zz-live","z-kci"]
    # Ordinary feeds retain existing stable ordering.
    assert [s.vehicle_id for s in limit_vehicle_states([a,b,live])] == ["a-bus","b-bus"]
