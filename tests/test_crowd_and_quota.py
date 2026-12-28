from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.corridors import build_jabodetabek_30_corridors
from backend.geometry import build_cumulative_distances
from backend.models import VehicleState
from backend.store import MemoryStore, grid_key
from backend.workers.traffic_poller import TomTomFlowProvider, poll_once, polling_interval

WIB = ZoneInfo("Asia/Jakarta")
NOW = datetime(2026, 12, 18, 8, 0, 0, tzinfo=WIB)


def _crowd_dataset() -> dict:
    coords = [(106.820, -6.390), (106.830, -6.370), (106.840, -6.350)]
    cum = build_cumulative_distances(coords)
    return {
        "routes": [
            {"route_id": "KRL-BOGOR", "mode_category": "rail", "traffic_weight": 0.0},
            {"route_id": "TJ-1", "mode_category": "brt", "traffic_weight": 0.9},
        ],
        "stops": [
            {"stop_id": "DP", "name": "Depok"},
            {"stop_id": "DPB", "name": "Depok Baru"},
            {"stop_id": "UI", "name": "Universitas Indonesia"},
        ],
        "patterns": [
            {
                "pattern_id": "KRL-BOGOR-0",
                "coords": coords,
                "cum_dist_m": cum,
                "stops": [
                    {"stop_id": "DP", "stop_dist_m": 0.0},
                    {"stop_id": "DPB", "stop_dist_m": cum[1]},
                    {"stop_id": "UI", "stop_dist_m": cum[2]},
                ],
            }
        ],
        "trips": [
            {
                "trip_id": "KRL-1192",
                "route_id": "KRL-BOGOR",
                "pattern_id": "KRL-BOGOR-0",
                "service_mask": 127,
                "start_sec": 7 * 3600 + 50 * 60,
                "end_sec": 8 * 3600 + 10 * 60,
                "train_number": "1192",
                "headsign": "Jakarta Kota",
                "car_count": 10,
                "car_length_m": 20.0,
            }
        ],
        "stop_times": [
            {"trip_id": "KRL-1192", "stop_seq": 1, "arrival_sec": 7 * 3600 + 50 * 60, "departure_sec": 7 * 3600 + 50 * 60},
            {"trip_id": "KRL-1192", "stop_seq": 2, "arrival_sec": 7 * 3600 + 59 * 60, "departure_sec": 8 * 3600 + 0 * 60},
            {"trip_id": "KRL-1192", "stop_seq": 3, "arrival_sec": 8 * 3600 + 10 * 60, "departure_sec": 8 * 3600 + 10 * 60},
        ],
    }


def _active_vehicle(vehicle_id: str, source: str = "schedule_sim") -> VehicleState:
    lon, lat = 106.825, -6.380
    return VehicleState(
        vehicle_id=vehicle_id,
        route_id="KRL-BOGOR",
        pattern_id="KRL-BOGOR-0",
        lat=lat,
        lon=lon,
        bearing=25.0,
        speed_mps=12.0,
        delay_sec=0.0,
        source=source,  # type: ignore[arg-type]
        confidence=0.95 if source == "live_gps" else 0.35,
        grid=grid_key(lon, lat),
        updated_at=NOW,
        mode_category="rail",
        train_number="1192",
    )


def test_adaptive_wib_intervals_and_tomtom_daily_cap_fallback(monkeypatch) -> None:
    monkeypatch.delenv("TOMTOM_PEAK_INTERVAL_SEC", raising=False)
    assert polling_interval(datetime(2026, 12, 18, 7, 30, tzinfo=WIB)) == 720
    assert polling_interval(datetime(2026, 12, 18, 12, 0, tzinfo=WIB)) == 1200
    assert polling_interval(datetime(2026, 12, 18, 17, 30, tzinfo=WIB)) == 720
    assert polling_interval(datetime(2026, 12, 18, 21, 0, tzinfo=WIB)) == 1800
    assert polling_interval(datetime(2026, 12, 18, 2, 0, tzinfo=WIB)) is None

    corridors = build_jabodetabek_30_corridors()
    assert len(corridors) == 30

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"flowSegmentData": {"currentSpeed": 25.2, "roadClosure": False}})

    provider = TomTomFlowProvider("demo-key", client=httpx.Client(transport=httpx.MockTransport(handler)))
    store = MemoryStore()
    # Cap at 10 calls out of 30 corridors -> first 10 use TomTom, remaining 20 fall back cleanly
    poll_once(store, provider, corridors, NOW, daily_quota=10)
    traffic = store.traffic()
    assert len(traffic) == 30
    assert sum(1 for v in traffic.values() if v["source"] == "tomtom") == 10
    assert sum(1 for v in traffic.values() if v["source"] == "historical_mock") == 20
    assert store.calls == {"2026-12-18": 10}


def test_traffic_corridors_endpoint_returns_30_corridors() -> None:
    store = MemoryStore()
    corridors = build_jabodetabek_30_corridors()
    store.set_traffic(
        {
            "C01": {
                "alpha": 1.5,
                "has_live_traffic": True,
                "speed_mps": 4.2,
                "free_flow_mps": 14.0,
                "congestion_ratio": 0.3,
                "source": "tomtom",
                "updated_at": NOW.isoformat(),
            }
        },
        ttl=600,
    )
    with TestClient(create_app(store, transit_data=_crowd_dataset())) as client:
        res = client.get("/api/traffic/corridors")
        assert res.status_code == 200
        body = res.json()
        assert len(body["corridors"]) == len(corridors) == 30
        c01 = next(c for c in body["corridors"] if c["corridor_id"] == "C01")
        assert c01["source"] == "tomtom"
        assert c01["congestion_ratio"] == pytest.approx(0.3)
        assert len(c01["coords"]) >= 2


def test_crowd_ping_validation_and_multi_rider_fusion() -> None:
    store = MemoryStore()
    vid = "2026-12-18:KRL-1192"
    store.flush([_active_vehicle(vid, "schedule_sim")])
    store.set_sim_time(NOW.isoformat(), ttl_sec=60)

    with TestClient(create_app(store, transit_data=_crowd_dataset())) as client:
        # 1. Reject poor GPS accuracy (> 80m)
        bad_acc = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-bad-acc", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 120},
        )
        assert bad_acc.status_code == 422

        # 2. Reject far off-route (> 75m)
        off_route = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-off-route", "vehicle_id": vid, "lat": -6.370, "lon": 106.850, "accuracy_m": 15},
        )
        assert off_route.status_code == 422

        # 3. Reject implausible speed (> 40 m/s for rail)
        too_fast = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-fast", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 15, "speed_mps": 55.0},
        )
        assert too_fast.status_code == 422

        # 4. Rider 1 valid ping -> promotes vehicle to crowd (confidence 0.78)
        r1 = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-rider-1", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 12, "speed_mps": 14.0},
        )
        assert r1.status_code == 200
        assert r1.json()["riders"] == 1
        assert r1.json()["confidence"] == pytest.approx(0.78)
        assert r1.json()["applied"] is True
        assert store.get_states([vid])[vid].source == "crowd"

        # 5. Rate limit for same session within 4s
        r1_spam = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-rider-1", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 12},
        )
        assert r1_spam.status_code == 429

        # 6. Rider 2 & Rider 3 -> confidence rises to 0.92, schedule_sim cannot overwrite
        r2 = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-rider-2", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 10, "speed_mps": 15.0},
        )
        assert r2.status_code == 200
        assert r2.json()["confidence"] == pytest.approx(0.85)

        r3 = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-rider-3", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 10, "speed_mps": 16.0},
        )
        assert r3.status_code == 200
        assert r3.json()["riders"] == 3
        assert r3.json()["confidence"] == pytest.approx(0.92)
        assert store.flush([_active_vehicle(vid, "schedule_sim")]) == 0

        # 7. DELETE cleans up session
        d1 = client.delete(f"/api/crowd/ping/{vid}", params={"session_id": "sess-rider-1"})
        assert d1.status_code == 200
        assert d1.json()["remaining_riders"] == 2

        # 8. live_gps (rank 4) still takes priority over crowd (rank 3)
        assert store.flush([_active_vehicle(vid, "live_gps")]) == 1
        r4 = client.post(
            "/api/crowd/ping",
            json={"session_id": "sess-rider-4", "vehicle_id": vid, "lat": -6.370, "lon": 106.830, "accuracy_m": 10},
        )
        assert r4.status_code == 200
        assert r4.json()["applied"] is False
        assert store.get_states([vid])[vid].source == "live_gps"
