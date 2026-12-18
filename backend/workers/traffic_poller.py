"""Adaptive corridor polling. The default provider never calls the network."""
import logging
import os
import time
from abc import ABC, abstractmethod
from datetime import datetime
from zoneinfo import ZoneInfo

from backend.config import Settings
from backend.store import RedisError, RedisStore, Store

WIB = ZoneInfo("Asia/Jakarta")
log = logging.getLogger(__name__)


def polling_interval(now: datetime) -> int | None:
    hour = now.astimezone(WIB).hour
    if 6 <= hour < 10 or 16 <= hour < 20:
        return 15 * 60
    if 10 <= hour < 16:
        return 30 * 60
    if 20 <= hour < 23:
        return 60 * 60
    return None


def traffic_alpha(typical: float, live: float) -> float:
    return max(0.85, min(2.5, typical / max(live, 0.01)))


def update_ema(typical: float, live: float) -> float:
    return 0.05 * live + 0.95 * typical


def update_hourly_profile(profile: list[float], hour: int, live: float) -> list[float]:
    """Return a new profile; persistence and quality checks belong to ingestion."""
    if len(profile) != 24 or not 0 <= hour < 24 or live <= 0:
        raise ValueError("Expected a 24-hour profile, valid hour and positive speed")
    result = profile.copy()
    result[hour] = update_ema(profile[hour], live)
    return result


class TrafficProvider(ABC):
    requires_quota = True

    @abstractmethod
    def speed_mps(self, corridor: dict, hour: int) -> float:
        """Return a speed in metres per second or raise on failure."""


class HistoricalMockProvider(TrafficProvider):
    requires_quota = False

    def speed_mps(self, corridor: dict, hour: int) -> float:
        # Illustrative slowdown for the offline fixture, not a live observation.
        factor = 0.8 if 6 <= hour < 10 or 16 <= hour < 20 else 1.0
        return float(corridor["typical_speed_mps"][hour]) * factor


class TomTomFlowProvider(TrafficProvider):
    """Integration seam. Implement only with an authorized provider account."""
    def __init__(self, api_key: str):
        self.api_key = api_key

    def speed_mps(self, corridor: dict, hour: int) -> float:
        raise NotImplementedError("TomTom integration is not enabled")


def poll_once(store: Store, provider: TrafficProvider, corridors: list[dict],
              now: datetime, daily_quota: int = 1400) -> int:
    now = now.astimezone(WIB)
    interval = polling_interval(now)
    values: dict[str, dict] = {}
    for corridor in corridors:
        typical = float(corridor["typical_speed_mps"][now.hour])
        alpha, live_ok = 1.0, False
        # A mock is a historical source, not a live traffic observation.
        if interval is not None:
            try:
                allowed = not provider.requires_quota or store.reserve_call(now.strftime("%Y%m%d"), daily_quota)
                if allowed:
                    speed = provider.speed_mps(corridor, now.hour)
                    if speed <= 0:
                        raise ValueError("Nonpositive traffic speed")
                    alpha = traffic_alpha(typical, speed)
                    live_ok = provider.requires_quota
            except Exception as exc:
                log.warning("Traffic provider failed for %s: %s", corridor["corridor_id"], exc)
        values[corridor["corridor_id"]] = {"alpha": alpha, "has_live_traffic": live_ok,
                                            "updated_at": now.isoformat()}
    # Night profile is refreshed hourly without any provider calls.
    store.set_traffic(values, (interval or 3600) + 120)
    return len(values)


def main() -> None:
    settings = Settings()
    if os.getenv("SIM_USE_SNAPSHOTS") == "1":
        from backend.workers.transit_simulator import load_snapshots
        corridors = load_snapshots(str(settings.static_dir))["corridors"]
    else:
        from backend.database import load_corridors
        corridors = load_corridors(settings.database_url)
    store = RedisStore(settings.redis_url)
    provider: TrafficProvider = (TomTomFlowProvider(settings.tomtom_key)
                                 if os.getenv("TRAFFIC_PROVIDER") == "tomtom" else HistoricalMockProvider())
    while True:
        now = datetime.now(WIB)
        try:
            poll_once(store, provider, corridors, now, settings.daily_quota)
        except RedisError as exc:
            log.warning("Traffic state unavailable: %s", exc)
            time.sleep(5)
            continue
        time.sleep(min(polling_interval(now) or 3600, 60))
        # Sleep until the next scheduled poll, checking boundaries once per minute.
        deadline = time.monotonic() + (polling_interval(now) or 3600) - 60
        while time.monotonic() < deadline:
            time.sleep(min(60, max(0, deadline - time.monotonic())))
            if polling_interval(datetime.now(WIB)) != polling_interval(now):
                break


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
