from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend.geometry import build_cumulative_distances, interpolate_on_pattern, locate_stop
from backend.store import MemoryStore
from backend.workers.transit_simulator import (ActiveTrip, PatternData, ScheduleIndex,
                                                flush_to_redis, step_trip)
from scripts.build_static_transit import seed_jabodetabek

WIB = ZoneInfo("Asia/Jakarta")
NOW = datetime(2026, 12, 18, 8, tzinfo=WIB)


def trip(weight: float) -> ActiveTrip:
    coords = [(106.0, -6.0), (106.01, -6.0)]
    cum = build_cumulative_distances(coords)
    pattern = PatternData("p", coords, cum, [0, cum[-1]], [(0, cum[-1], "c")])
    return ActiveTrip("v", "r", pattern, weight, [0, 1000], [0, 1000], 0, 1000, last_at=NOW)


def test_geometry() -> None:
    t = trip(0)
    c, d = t.pattern.coords, t.pattern.cum_dist_m
    assert 1100 < d[-1] < 1120
    assert interpolate_on_pattern(c, d, 0)[:2] == pytest.approx(c[0])
    lon, lat, bearing = interpolate_on_pattern(c, d, d[-1] / 2)
    assert (lon, lat) == pytest.approx((106.005, -6))
    assert bearing == pytest.approx(90, abs=0.001)
    assert interpolate_on_pattern(c, d, d[-1])[:2] == pytest.approx(c[-1])
    assert locate_stop(c, d, (106.005, -6)) == pytest.approx(d[-1] / 2)


def test_rail_mixed_and_recovery() -> None:
    rail, mixed = trip(0), trip(0.9)
    slow = {"c": {"alpha": 2.0, "has_live_traffic": True}}
    r = step_trip(rail, NOW + timedelta(seconds=5), slow)
    m = step_trip(mixed, NOW + timedelta(seconds=5), slow)
    assert r and m
    assert r.delay_sec == 0
    assert 0 < m.delay_sec < 5
    old_lon = m.lon
    m2 = step_trip(mixed, NOW + timedelta(seconds=10), {"c": {"alpha": 1.0}})
    assert m2 and 0 < m2.delay_sec < m.delay_sec
    assert old_lon < m2.lon < old_lon + 0.001


def test_live_override_is_preserved() -> None:
    store = MemoryStore()
    state = step_trip(trip(0), NOW, {})
    assert state
    store.live_override_ids.add("v")
    assert flush_to_redis(store, [state]) == 0
    store.live_override_ids.clear()
    assert flush_to_redis(store, [state], {"v"}) == 0
    assert flush_to_redis(store, [state]) == 1


def test_schedule_starts_once_and_respects_day() -> None:
    index = ScheduleIndex(seed_jabodetabek())
    assert index.due(NOW)
    assert index.due(NOW + timedelta(seconds=5)) == []


def test_compiled_schedule_survives_source_release() -> None:
    data = seed_jabodetabek()
    index = ScheduleIndex(data)
    data.clear()

    due = index.due(NOW)
    assert due
    assert step_trip(due[0], NOW, {}) is not None


def test_overnight_trip_is_not_restarted() -> None:
    data = seed_jabodetabek()
    data["trips"] = data["trips"][:1]
    t = data["trips"][0]
    duration = t["end_sec"] - t["start_sec"]
    t["start_sec"], t["end_sec"] = 85800, 85800 + duration
    for s in data["stop_times"]:
        if s["trip_id"] == t["trip_id"]:
            s["arrival_sec"] += 85800 - 18000
            s["departure_sec"] += 85800 - 18000
    index = ScheduleIndex(data)
    before = datetime(2026, 12, 18, 23, 55, tzinfo=WIB)
    assert len(index.due(before)) == 1
    assert index.due(before + timedelta(minutes=10)) == []
