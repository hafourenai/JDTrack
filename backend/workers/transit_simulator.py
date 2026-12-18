"""In-memory schedule simulation with incremental, traffic-adjusted progress."""
import logging
import os
import time
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from backend.config import Settings
from backend.geometry import Coord, interpolate_on_pattern
from backend.models import VehicleState
from backend.store import RedisError, RedisStore, Store, grid_key

WIB = ZoneInfo("Asia/Jakarta")
TICK_SECONDS = 5


@dataclass(frozen=True)
class PatternData:
    pattern_id: str
    coords: list[Coord]
    cum_dist_m: list[float]
    stop_distances: list[float]
    corridors: list[tuple[float, float, str]]


@dataclass
class ActiveTrip:
    vehicle_id: str
    route_id: str
    pattern: PatternData
    traffic_weight: float
    # Absolute service-day seconds, including dwell at each stop.
    arrivals: list[float]
    departures: list[float]
    start_sec: float
    end_sec: float
    progress_sec: float = 0
    delay_sec: float = 0
    last_at: datetime | None = None


def scheduled_motion(trip: ActiveTrip) -> tuple[float, float]:
    """Return distance and scheduled speed, respecting stop dwell."""
    dists, t = trip.pattern.stop_distances, trip.start_sec + trip.progress_sec
    i = max(0, min(len(dists) - 1, bisect_right(trip.arrivals, t) - 1))
    if i >= len(dists) - 1 or t <= trip.departures[i]:
        return dists[i], 0.0
    span = trip.arrivals[i + 1] - trip.departures[i]
    if span <= 0:
        return dists[i + 1], 0.0
    f = max(0.0, min(1.0, (t - trip.departures[i]) / span))
    return dists[i] + f * (dists[i + 1] - dists[i]), (dists[i + 1] - dists[i]) / span


def step_trip(trip: ActiveTrip, now: datetime, traffic: dict[str, dict]) -> VehicleState | None:
    distance, _ = scheduled_motion(trip)
    alpha, has_traffic = 1.0, False
    for start, end, cid in trip.pattern.corridors:
        if start <= distance <= end and cid in traffic:
            alpha = float(traffic[cid].get("alpha", 1.0))
            has_traffic = bool(traffic[cid].get("has_live_traffic", False))
            break
    factor = max(0.01, 1 + trip.traffic_weight * (alpha - 1))
    if alpha <= 1 and trip.delay_sec > 0:
        factor = min(factor, 1 - 0.15 * trip.traffic_weight)
    elif alpha >= 1 and trip.delay_sec < 0:
        factor = max(factor, 1 + 0.15 * trip.traffic_weight)
    if trip.last_at is not None:
        dt = max(0.0, (now - trip.last_at).total_seconds())
        # Bound accumulated delay and advance continuously, even when traffic changes.
        next_delay = max(-120.0, min(2700.0, trip.delay_sec + dt - dt / factor))
        if alpha == 1 and trip.delay_sec > 0:
            next_delay = max(0.0, next_delay)
        elif alpha == 1 and trip.delay_sec < 0:
            next_delay = min(0.0, next_delay)
        trip.progress_sec += max(0.0, dt - (next_delay - trip.delay_sec))
        trip.delay_sec = next_delay
    trip.last_at = now
    if trip.start_sec + trip.progress_sec > trip.end_sec:
        return None
    distance, speed = scheduled_motion(trip)
    lon, lat, bearing = interpolate_on_pattern(trip.pattern.coords, trip.pattern.cum_dist_m, distance)
    adjusted = trip.traffic_weight > 0 and (has_traffic or alpha != 1 or trip.delay_sec != 0)
    return VehicleState(vehicle_id=trip.vehicle_id, route_id=trip.route_id,
                        pattern_id=trip.pattern.pattern_id, lat=lat, lon=lon, bearing=bearing,
                        speed_mps=speed / factor, delay_sec=trip.delay_sec,
                        source="schedule_traffic_sim" if adjusted else "schedule_sim",
                        confidence=0.55 if adjusted and has_traffic else 0.35,
                        grid=grid_key(lon, lat), updated_at=now)


class ScheduleIndex:
    """Compile once; rebuild the small service-day event queue at midnight."""
    def __init__(self, data: dict):
        routes = {r["route_id"]: float(r["traffic_weight"]) for r in data["routes"]}
        maps: dict[str, list] = {}
        for m in data["corridor_map"]:
            maps.setdefault(m["pattern_id"], []).append((m["start_dist_m"], m["end_dist_m"], m["corridor_id"]))
        patterns = {p["pattern_id"]: PatternData(p["pattern_id"], [tuple(c) for c in p["coords"]],
                    p["cum_dist_m"], [s["stop_dist_m"] for s in p["stops"]], maps.get(p["pattern_id"], []))
                    for p in data["patterns"]}
        times: dict[str, list] = {}
        for s in data["stop_times"]:
            times.setdefault(s["trip_id"], []).append(s)
        self.templates = []
        for t in data["trips"]:
            st = sorted(times.get(t["trip_id"], []), key=lambda s: s["stop_seq"])
            p = patterns[t["pattern_id"]]
            if len(st) >= 2 and len(st) == len(p.stop_distances):
                self.templates.append((t, p, routes[t["route_id"]],
                                       [s["arrival_sec"] for s in st], [s["departure_sec"] for s in st]))
        self.max_day = max((t["end_sec"] // 86400 for t in data["trips"]), default=0)
        self.day: date | None = None
        self.events: list[tuple] = []
        self.cursor = 0
        self.started: set[tuple[date, str]] = set()

    def due(self, now: datetime) -> list[ActiveTrip]:
        now = now.astimezone(WIB)
        if self.day != now.date():
            self.day = now.date()
            self.started = {(day, tid) for day, tid in self.started
                            if day >= now.date() - timedelta(days=self.max_day)}
            self.events = []
            for offset in range(self.max_day + 1):
                day = now.date() - timedelta(days=offset)
                midnight = datetime.combine(day, datetime.min.time(), WIB)
                for t, p, weight, arrivals, departures in self.templates:
                    if t["service_mask"] & (1 << day.weekday()):
                        start = midnight + timedelta(seconds=t["start_sec"])
                        self.events.append((start, day, t, p, weight, arrivals, departures))
            self.events.sort(key=lambda x: x[0])
            self.cursor = 0
        result = []
        while self.cursor < len(self.events) and self.events[self.cursor][0] <= now:
            start, day, t, p, weight, arrivals, departures = self.events[self.cursor]
            self.cursor += 1
            elapsed = (now - start).total_seconds()
            key = (day, t["trip_id"])
            if key in self.started or elapsed > t["end_sec"] - t["start_sec"]:
                continue
            self.started.add(key)
            result.append(ActiveTrip(f'{day}:{t["trip_id"]}', t["route_id"], p, weight,
                          arrivals, departures, t["start_sec"], t["end_sec"],
                          progress_sec=elapsed, last_at=now))
        return result


def active_trips(data: dict, now: datetime) -> list[ActiveTrip]:
    return ScheduleIndex(data).due(now)


def flush_to_redis(store: Store, states: list[VehicleState], live_override_ids: set[str] | None = None) -> int:
    # Redis also checks vehicles:live_trips atomically during flush.
    overrides = live_override_ids or set()
    return store.flush([s for s in states if s.vehicle_id not in overrides])


def load_snapshots(path: str) -> dict:
    import json
    from pathlib import Path
    root = Path(path)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    data: dict = {}
    for name in ("core", "patterns", "rest"):
        data.update(json.loads((root / manifest["files"][name]).read_text(encoding="utf-8")))
    return data


def main() -> None:
    settings = Settings()
    if os.getenv("SIM_USE_SNAPSHOTS") == "1":
        data = load_snapshots(str(settings.static_dir))
    else:
        from backend.database import load_data
        data = load_data(settings.database_url)
    store = RedisStore(settings.redis_url)
    schedule = ScheduleIndex(data)
    active: list[ActiveTrip] = []
    while True:
        now = datetime.now(WIB)
        active.extend(schedule.due(now))
        try:
            traffic = store.traffic()
        except RedisError as exc:
            logging.warning("Traffic state unavailable: %s", exc)
            time.sleep(TICK_SECONDS)
            continue
        states = []
        remaining = []
        for trip in active:
            state = step_trip(trip, now, traffic)
            if state is not None:
                states.append(state)
                remaining.append(trip)
        active = remaining
        try:
            flush_to_redis(store, states)
        except RedisError as exc:
            logging.warning("Vehicle state unavailable: %s", exc)
        time.sleep(TICK_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
