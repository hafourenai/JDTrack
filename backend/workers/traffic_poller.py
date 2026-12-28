"""Adaptive corridor polling. The default provider never calls the network."""
import logging
import os
import time
from abc import ABC, abstractmethod
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from backend.config import Settings
from backend.logging_security import configure_http_logging
from backend.store import RedisError, RedisStore, Store

WIB = ZoneInfo("Asia/Jakarta")
log = logging.getLogger(__name__)


def polling_interval(now: datetime) -> int | None:
    hour = now.astimezone(WIB).hour
    if 6 <= hour < 9 or 16 <= hour < 20:
        # 35 peak rounds + 21 midday + 6 evening = 1,860 calls for 30 corridors.
        try:
            return max(720, int(os.getenv("TOMTOM_PEAK_INTERVAL_SEC", "720")))
        except ValueError:
            return 720
    if 9 <= hour < 16:
        return 1200
    if 20 <= hour < 23:
        return 1800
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


def corridor_midpoint(corridor: dict) -> tuple[float, float]:
    """Return (lat, lon) midpoint for a corridor dict from PostGIS or snapshots."""
    coords = corridor.get("coords")
    if coords:
        lon0, lat0 = coords[0]
        lon1, lat1 = coords[-1]
        return 0.5 * (float(lat0) + float(lat1)), 0.5 * (float(lon0) + float(lon1))
    if all(k in corridor and corridor[k] is not None for k in ("start_lat", "start_lon", "end_lat", "end_lon")):
        return (
            0.5 * (float(corridor["start_lat"]) + float(corridor["end_lat"])),
            0.5 * (float(corridor["start_lon"]) + float(corridor["end_lon"])),
        )
    raise ValueError(f"Corridor {corridor.get('corridor_id')} missing coordinates")


class TomTomFlowProvider(TrafficProvider):
    """TomTom Traffic Flow Segment v4 adapter with circuit breaker."""

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | None = None,
        base_url: str = "https://api.tomtom.com",
    ):
        if not api_key or not api_key.strip():
            raise ValueError("TOMTOM_API_KEY is required for TomTomFlowProvider")
        self.api_key = api_key.strip()
        self._client = client or httpx.Client(timeout=5.0)
        self._base_url = base_url.rstrip("/")
        self._consecutive_failures = 0
        self._open_until_mono = 0.0

    def speed_mps(self, corridor: dict, hour: int) -> float:
        now_mono = time.monotonic()
        if now_mono < self._open_until_mono:
            raise RuntimeError("TomTom circuit breaker open")
        lat, lon = corridor_midpoint(corridor)
        url = f"{self._base_url}/traffic/services/4/flowSegmentData/absolute/10/json"
        try:
            resp = self._client.get(
                url,
                params={"point": f"{lat:.6f},{lon:.6f}", "unit": "KMPH", "key": self.api_key},
            )
            resp.raise_for_status()
            payload = resp.json()
            seg = payload.get("flowSegmentData") or {}
            if seg.get("roadClosure"):
                self._consecutive_failures = 0
                return 1.0
            kmph = float(seg["currentSpeed"])
            if kmph <= 0:
                raise ValueError(f"Nonpositive currentSpeed: {kmph}")
            self._consecutive_failures = 0
            return kmph / 3.6
        except Exception:
            self._consecutive_failures += 1
            if self._consecutive_failures >= 3:
                self._open_until_mono = time.monotonic() + 300.0
            raise


def poll_once(store: Store, provider: TrafficProvider, corridors: list[dict],
              now: datetime, daily_quota: int = 2200) -> int:
    now = now.astimezone(WIB)
    interval = polling_interval(now)
    day_key = now.strftime("%Y-%m-%d")
    daily_quota = min(daily_quota, 2200)
    values: dict[str, dict] = {}
    for corridor in corridors:
        typical = float(corridor["typical_speed_mps"][now.hour])
        free_flow = float(corridor.get("freeflow_speed_mps") or typical or 14.0)
        speed = typical
        alpha, live_ok, source = 1.0, False, "historical_mock"
        # A mock is a historical source, not a live traffic observation.
        if interval is not None:
            try:
                allowed = not provider.requires_quota or store.reserve_call(day_key, daily_quota)
                if allowed:
                    cand = provider.speed_mps(corridor, now.hour)
                    if cand <= 0:
                        raise ValueError("Nonpositive traffic speed")
                    speed = cand
                    alpha = traffic_alpha(typical, speed)
                    live_ok = provider.requires_quota
                    source = "tomtom" if live_ok else "historical_mock"
            except Exception as exc:
                log.warning("Traffic provider failed for %s: %s", corridor["corridor_id"], type(exc).__name__)
        ratio = round(min(1.0, max(0.0, speed / max(free_flow, 0.01))), 3)
        values[corridor["corridor_id"]] = {
            "alpha": alpha,
            "has_live_traffic": live_ok,
            "speed_mps": round(speed, 2),
            "free_flow_mps": round(free_flow, 2),
            "congestion_ratio": ratio,
            "source": source,
            "updated_at": now.isoformat(),
        }
    # Night profile is refreshed hourly without any provider calls.
    store.set_traffic(values, (interval or 3600) + 120)
    live = sum(v["has_live_traffic"] for v in values.values())
    log.info("Polled %d corridors: live=%d historical=%d", len(values), live, len(values) - live)
    return len(values)


def main() -> None:
    configure_http_logging()
    settings = Settings()
    if os.getenv("SIM_USE_SNAPSHOTS") == "1":
        from backend.workers.transit_simulator import load_snapshots
        corridors = load_snapshots(str(settings.static_dir)).get("corridors", [])
    else:
        from backend.database import load_corridors
        corridors = load_corridors(settings.database_url)
    if not corridors:
        from backend.corridors import build_jabodetabek_30_corridors
        corridors = build_jabodetabek_30_corridors()
        log.info("No corridors in store/DB; using built-in 30 Jabodetabek arterial corridors")
    store = RedisStore(settings.redis_url)
    use_tomtom = os.getenv("TRAFFIC_PROVIDER") == "tomtom" and bool(settings.tomtom_key.strip())
    if os.getenv("TRAFFIC_PROVIDER") == "tomtom" and not settings.tomtom_key.strip():
        log.warning("TRAFFIC_PROVIDER=tomtom but TOMTOM_API_KEY is empty; falling back to HistoricalMockProvider")
    provider: TrafficProvider = (
        TomTomFlowProvider(settings.tomtom_key) if use_tomtom else HistoricalMockProvider()
    )
    while True:
        now = datetime.now(WIB)
        try:
            poll_once(store, provider, corridors, now, settings.tomtom_daily_cap)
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
