import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from backend.geometry import build_cumulative_distances
from backend.models import VehicleState
from backend.store import MemoryStore, grid_key
from backend.workers.realtime_ingestor import (
    GtfsRtAdapter,
    StationDelayAdapter,
    TripResolver,
    ingest_once,
)
from backend.workers.traffic_poller import TomTomFlowProvider, poll_once
from backend.workers.transit_simulator import (
    ActiveTrip,
    PatternData,
    adopt_live_state,
    flush_to_redis,
    motion_details,
    step_trip,
)

WIB = ZoneInfo("Asia/Jakarta")
NOW = datetime(2026, 12, 18, 8, 0, 0, tzinfo=WIB)


def _sample_dataset() -> dict:
    coords = [(106.820, -6.390), (106.830, -6.370), (106.840, -6.350)]
    cum = build_cumulative_distances(coords)
    return {
        "routes": [
            {
                "route_id": "KRL-BOGOR",
                "mode_category": "rail",
                "traffic_weight": 0.0,
            }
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
        "corridor_map": [],
        "trips": [
            {
                "trip_id": "KRL-1192",
                "route_id": "KRL-BOGOR",
                "pattern_id": "KRL-BOGOR-0",
                "service_mask": 127,
                "start_sec": 7 * 3600 + 50 * 60,  # 07:50
                "end_sec": 8 * 3600 + 10 * 60,    # 08:10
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


def _make_state(vehicle_id: str, source: str, lon: float = 106.83, lat: float = -6.37) -> VehicleState:
    return VehicleState(
        vehicle_id=vehicle_id,
        route_id="KRL-BOGOR",
        pattern_id="KRL-BOGOR-0",
        lat=lat,
        lon=lon,
        bearing=0.0,
        speed_mps=12.0,
        delay_sec=120.0 if source in ("live_gps", "crowd") else 0.0,
        source=source,  # type: ignore[arg-type]
        confidence=0.95 if source == "live_gps" else (0.82 if source == "crowd" else 0.35),
        grid=grid_key(lon, lat),
        updated_at=NOW,
    )


def test_priority_lock_and_ttl_expiry() -> None:
    store = MemoryStore()
    sim = _make_state("2026-12-18:KRL-1192", "schedule_sim")
    crowd = _make_state("2026-12-18:KRL-1192", "crowd")
    live = _make_state("2026-12-18:KRL-1192", "live_gps")

    assert store.flush([sim]) == 1
    assert store.flush([crowd]) == 1
    assert store.get_states(["2026-12-18:KRL-1192"])["2026-12-18:KRL-1192"].source == "crowd"

    # Lower-priority sim cannot overwrite active crowd lock
    assert store.flush([sim]) == 0

    # Higher-priority live_gps overwrites crowd
    assert store.flush([live], ttl_sec=1) == 1
    assert store.get_states(["2026-12-18:KRL-1192"])["2026-12-18:KRL-1192"].source == "live_gps"
    assert store.flush([crowd]) == 0

    # Once live lock expires, simulator can resume writing
    store.locks["2026-12-18:KRL-1192"] = (4, time.time() - 1.0)
    store.expiry["2026-12-18:KRL-1192"] = time.time() - 1.0
    assert store.flush([sim]) == 1
    assert store.get_states(["2026-12-18:KRL-1192"])["2026-12-18:KRL-1192"].source == "schedule_sim"


def test_feed_connected_ttl_expires() -> None:
    store = MemoryStore()
    store.set_feed_connected(True, ttl_sec=1)
    assert store.feed_connected() is True
    store.connected_expiry = time.time() - 1.0
    assert store.feed_connected() is False


def test_delay_carryover_and_smooth_decay() -> None:
    coords = [(106.0, -6.0), (106.02, -6.0)]
    cum = build_cumulative_distances(coords)
    pattern = PatternData("p", coords, cum, [0.0, cum[-1]], [])
    trip = ActiveTrip(
        vehicle_id="2026-12-18:T1",
        route_id="KRL-BOGOR",
        pattern=pattern,
        traffic_weight=0.0,
        arrivals=[0.0, 600.0],
        departures=[0.0, 600.0],
        start_sec=0.0,
        end_sec=600.0,
        last_at=NOW,
    )
    live = _make_state("2026-12-18:T1", "live_gps").model_copy(
        update={"dist_m": cum[-1] * 0.4, "delay_sec": 300.0}
    )
    adopt_live_state(trip, live, NOW)
    assert trip.carryover_active is True
    assert trip.delay_sec == pytest.approx(300.0)
    dist_before = motion_details(trip).dist_m
    assert dist_before == pytest.approx(cum[-1] * 0.4, abs=1.0)

    # Advance 60s after live lock expires: delay decays smoothly and dist_m moves forward (never backward)
    s1 = step_trip(trip, NOW + timedelta(seconds=60), {})
    assert s1 is not None
    assert 200.0 < s1.delay_sec < 260.0
    assert s1.dist_m > dist_before

    # Advance another 120s: delay continues decaying toward 0 and dist_m keeps advancing
    s2 = step_trip(trip, NOW + timedelta(seconds=180), {})
    assert s2 is not None
    assert 100.0 < s2.delay_sec < s1.delay_sec
    assert s2.dist_m > s1.dist_m


def test_tomtom_provider_and_circuit_breaker() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.params["unit"] == "KMPH"
        assert request.url.params["key"] == "demo-key"
        if calls == 1:
            return httpx.Response(200, json={"flowSegmentData": {"currentSpeed": 36.0, "roadClosure": False}})
        if calls == 2:
            return httpx.Response(200, json={"flowSegmentData": {"currentSpeed": 0.0, "roadClosure": True}})
        return httpx.Response(503)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TomTomFlowProvider("demo-key", client=client)
    corridors = [
        {
            "corridor_id": "C1",
            "coords": [(106.82, -6.20), (106.82, -6.22)],
            "typical_speed_mps": [10.0] * 24,
        }
    ]
    store = MemoryStore()
    poll_once(store, provider, corridors, NOW, daily_quota=100)
    assert store.traffic()["C1"]["has_live_traffic"] is True
    assert store.traffic()["C1"]["alpha"] == pytest.approx(1.0)

    # Road closure clamps to 1.0 m/s -> alpha hits upper bound 2.5
    poll_once(store, provider, corridors, NOW, daily_quota=100)
    assert store.traffic()["C1"]["alpha"] == pytest.approx(2.5)

    # 3 consecutive failures trip the circuit breaker
    for _ in range(3):
        with pytest.raises(httpx.HTTPStatusError):
            provider.speed_mps(corridors[0], 8)
    with pytest.raises(RuntimeError, match="circuit breaker"):
        provider.speed_mps(corridors[0], 8)


def test_realtime_ingestor_gtfs_rt_and_station_delay_fixtures() -> None:
    data = _sample_dataset()
    resolver = TripResolver(data)
    store = MemoryStore()

    gtfs_rt_payload = json.dumps(
        {
            "entity": [
                {
                    "id": "e1",
                    "vehicle": {
                        "trip": {"trip_id": "KRL-1192"},
                        "vehicle": {"label": "1192"},
                        "position": {"latitude": -6.370, "longitude": 106.830, "bearing": 12.0, "speed": 14.0},
                        "timestamp": int(NOW.timestamp()),
                        "delay_sec": 180.0,
                    },
                }
            ]
        }
    ).encode("utf-8")

    gtfs_adapter = GtfsRtAdapter(fetch_bytes=lambda: gtfs_rt_payload)
    count = ingest_once(store, [gtfs_adapter], resolver, NOW)
    assert count == 1
    assert store.feed_connected() is True
    st = store.get_states(["2026-12-18:KRL-1192"])["2026-12-18:KRL-1192"]
    assert st.source == "live_gps"
    assert st.confidence == pytest.approx(0.95)
    assert st.delay_sec == pytest.approx(180.0)

    # Simulator flush cannot overwrite active live_gps
    sim_state = _make_state("2026-12-18:KRL-1192", "schedule_sim")
    assert flush_to_redis(store, [sim_state]) == 0

    # StationDelayAdapter fixture (new store)
    store2 = MemoryStore()
    station_adapter = StationDelayAdapter(
        fetch_json=lambda: [
            {
                "train_number": "1192",
                "last_stop_name": "Depok Baru",
                "delay_sec": 240,
                "observed_at": NOW.isoformat(),
            }
        ]
    )
    assert ingest_once(store2, [station_adapter], resolver, NOW) == 1
    st2 = store2.get_states(["2026-12-18:KRL-1192"])["2026-12-18:KRL-1192"]
    assert st2.source == "live_gps"
    assert st2.delay_sec == pytest.approx(240.0)
    assert st2.dist_m >= data["patterns"][0]["stops"][1]["stop_dist_m"] - 1e-6
