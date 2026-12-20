from datetime import datetime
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


def test_schedule_and_quota() -> None:
    assert [polling_interval(at(h)) for h in (0, 6, 9, 16, 20, 23)] == [None, 600, 1200, 600, 1800, None]
    store = MemoryStore()
    poll_once(store, SlowProvider(), CORRIDORS, at(8), daily_quota=2)
    assert [v["alpha"] for v in store.traffic().values()] == [2, 2, 1]
    assert [v["source"] for v in store.traffic().values()] == ["tomtom", "tomtom", "historical_mock"]
    assert store.calls == {"2026-12-18": 2}
    poll_once(store, SlowProvider(), CORRIDORS, at(8), daily_quota=2)
    assert all(v["alpha"] == 1 and v["source"] == "historical_mock" for v in store.traffic().values())
    poll_once(store, SlowProvider(), CORRIDORS, at(0), daily_quota=100)
    assert store.calls == {"2026-12-18": 2}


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
