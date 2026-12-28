from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from backend.store import MemoryStore
from backend.workers.traffic_poller import (HistoricalMockProvider, TrafficProvider, poll_once,
                                            polling_interval, traffic_alpha, update_ema,
                                            update_hourly_profile)

WIB = ZoneInfo("Asia/Jakarta")
CORRIDORS = [{"corridor_id": str(i), "typical_speed_mps": [10.0] * 24} for i in range(3)]


class SlowProvider(TrafficProvider):
    def speed_mps(self, corridor: dict, hour: int) -> float:
        return 5.0


class BrokenProvider(TrafficProvider):
    def speed_mps(self, corridor: dict, hour: int) -> float:
        raise RuntimeError("offline")


def at(hour: int) -> datetime:
    return datetime(2026, 12, 18, hour, tzinfo=WIB)


def test_schedule_and_quota(monkeypatch) -> None:
    monkeypatch.delenv("TOMTOM_PEAK_INTERVAL_SEC", raising=False)
    assert [polling_interval(at(h)) for h in (0, 6, 9, 16, 20, 23)] == [None, 720, 1200, 720, 1800, None]
    store = MemoryStore()
    poll_once(store, SlowProvider(), CORRIDORS, at(8), daily_quota=2)
    assert [v["alpha"] for v in store.traffic().values()] == [2, 2, 1]
    assert [v["source"] for v in store.traffic().values()] == ["tomtom", "tomtom", "historical_mock"]
    assert store.calls == {"2026-12-18": 2}
    poll_once(store, SlowProvider(), CORRIDORS, at(8), daily_quota=2)
    assert all(v["alpha"] == 1 and v["source"] == "historical_mock" for v in store.traffic().values())
    poll_once(store, SlowProvider(), CORRIDORS, at(0), daily_quota=100)
    assert store.calls == {"2026-12-18": 2}


def test_full_wib_day_fits_quota(monkeypatch) -> None:
    from backend.corridors import build_jabodetabek_30_corridors

    monkeypatch.delenv("TOMTOM_PEAK_INTERVAL_SEC", raising=False)
    store = MemoryStore()
    corridors = build_jabodetabek_30_corridors()
    provider = SlowProvider()
    now = at(0)
    while now < at(0) + timedelta(days=1):
        poll_once(store, provider, corridors, now.astimezone(timezone.utc), daily_quota=2200)
        assert all(v["has_live_traffic"] == (polling_interval(now) is not None)
                   for v in store.traffic().values())
        now += timedelta(seconds=polling_interval(now) or 3600)
    assert store.calls == {"2026-12-18": 1860}
    assert store.calls["2026-12-18"] <= 2100 <= 2200
    for value, expected in [("600", 720), ("bad", 720), ("900", 900)]:
        monkeypatch.setenv("TOMTOM_PEAK_INTERVAL_SEC", value)
        assert polling_interval(at(8)) == expected


def test_daily_cap_cannot_exceed_2200() -> None:
    store = MemoryStore()
    store.calls["2026-12-18"] = 2199
    poll_once(store, SlowProvider(), CORRIDORS, at(8), daily_quota=5000)
    assert store.calls["2026-12-18"] == 2200
    assert sum(v["has_live_traffic"] for v in store.traffic().values()) == 1


def test_failure_and_bounds() -> None:
    store = MemoryStore()
    poll_once(store, BrokenProvider(), CORRIDORS, at(8))
    assert all(v["alpha"] == 1 and not v["has_live_traffic"] for v in store.traffic().values())
    assert traffic_alpha(10, 0) == 2.5
    assert traffic_alpha(10, 100) == 0.85
    assert update_ema(10, 20) == 10.5
    assert update_hourly_profile([10.0] * 24, 8, 20)[8] == 10.5
    poll_once(store, HistoricalMockProvider(), CORRIDORS, at(8))
    assert all(v["alpha"] == 1.25 and not v["has_live_traffic"] and v["source"] == "historical_mock" for v in store.traffic().values())
