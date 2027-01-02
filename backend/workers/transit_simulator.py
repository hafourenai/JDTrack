"""In-memory schedule simulation with smooth S-curve motion, dwell status, and ETA."""
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import cos, exp, pi, sin
import logging
import os
import time
from zoneinfo import ZoneInfo

from backend.config import Settings
from backend.schedule import audited_schedule_data, iso_date, trusted_schedule_window, vehicle_schedule, planned_trip_schedule, planned_day_allowed, dated_snapshot_routes
from backend.geometry import Coord, interpolate_on_pattern
from backend.models import SOURCE_RANK, ModeCategory, VehicleState, VehicleStatus, has_verified_car_count
from backend.store import RedisError, RedisStore, Store, grid_key

WIB = ZoneInfo("Asia/Jakarta")
TICK_SECONDS = 5
CARRYOVER_TAU_SEC = 240.0


@dataclass(frozen=True)
class PatternData:
    pattern_id: str
    coords: list[Coord]
    cum_dist_m: list[float]
    stop_distances: list[float]
    corridors: list[tuple[float, float, str]]
    stop_names: list[str] = field(default_factory=list)
    max_estimated_speed_mps: float | None = None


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
    mode_category: ModeCategory = "mixed"
    train_number: str | None = None
    headsign: str | None = None
    car_count: int = 1
    car_length_m: float = 20.0
    car_count_verified: bool = False
    service_day: date | None = None
    carryover_active: bool = False
    schedule: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MotionState:
    dist_m: float
    speed_mps: float
    status: VehicleStatus
    prev_stop_name: str | None
    next_stop_name: str | None
    next_arrival_sec: int | None


def trapezoid_profile(u: float, span_sec: float, *,
                      max_speed_multiplier: float | None = None) -> tuple[float, float]:
    """C2-smooth sinusoidal acceleration-cruise-deceleration S-curve.

    Returns (position_fraction in [0, 1], speed_multiplier >= 0).
    """
    if u <= 0.0:
        return 0.0, 0.0
    if u >= 1.0:
        return 1.0, 0.0

    r = min(0.35, max(0.15, 24.0 / max(span_sec, 1.0)))
    if max_speed_multiplier is not None:
        if max_speed_multiplier < 1.0 - 1e-9:
            raise ValueError("Scheduled segment exceeds estimated speed envelope")
        r = min(r, max(0.0, 1.0 - 1.0 / max(1.0, max_speed_multiplier)))
        if r < 1e-8:
            return u, 1.0
    w_max = 1.0 / (1.0 - r)

    if u < r:
        angle = pi * u / r
        w = 0.5 * w_max * (1.0 - cos(angle))
        p = 0.5 * w_max * (u - (r / pi) * sin(angle))
        return p, w
    if u <= 1.0 - r:
        return w_max * (u - 0.5 * r), w_max

    v = 1.0 - u
    angle = pi * v / r
    w = 0.5 * w_max * (1.0 - cos(angle))
    p = 1.0 - 0.5 * w_max * (v - (r / pi) * sin(angle))
    return p, w


def segment_profile(pattern: PatternData, distance_m: float, span_sec: float,
                    u: float) -> tuple[float, float]:
    """Reduce the ramp for opted-in visual estimates, preserving timetable anchors."""
    cap = pattern.max_estimated_speed_mps
    limit = cap * span_sec / distance_m if cap is not None and distance_m > 0 else None
    return trapezoid_profile(u, span_sec, max_speed_multiplier=limit)


def motion_details(trip: ActiveTrip) -> MotionState:
    """Compute distance, speed, dwell status, and stop context using S-curve physics."""
    dists = trip.pattern.stop_distances
    names = trip.pattern.stop_names
    n_stops = len(dists)
    eff_sec = trip.start_sec + trip.progress_sec

    def stop_name(idx: int) -> str | None:
        return names[idx] if 0 <= idx < len(names) else None

    if n_stops == 0:
        return MotionState(0.0, 0.0, "STOPPED_AT", None, None, None)

    if eff_sec < trip.arrivals[0]:
        return MotionState(
            dist_m=dists[0],
            speed_mps=0.0,
            status="STOPPED_AT",
            prev_stop_name=stop_name(0),
            next_stop_name=stop_name(1) if n_stops > 1 else None,
            next_arrival_sec=int(round(trip.arrivals[1])) if n_stops > 1 else None,
        )

    i = max(0, min(n_stops - 1, bisect_right(trip.arrivals, eff_sec) - 1))

    # Reached final terminal stop
    if i >= n_stops - 1:
        return MotionState(
            dist_m=dists[-1],
            speed_mps=0.0,
            status="STOPPED_AT",
            prev_stop_name=stop_name(n_stops - 1),
            next_stop_name=None,
            next_arrival_sec=None,
        )

    # Dwelling at station i (arrival_sec <= eff_sec <= departure_sec)
    if eff_sec <= trip.departures[i]:
        return MotionState(
            dist_m=dists[i],
            speed_mps=0.0,
            status="STOPPED_AT",
            prev_stop_name=stop_name(i),
            next_stop_name=stop_name(i + 1),
            next_arrival_sec=int(round(trip.arrivals[i + 1])),
        )

    span = trip.arrivals[i + 1] - trip.departures[i]
    if span <= 0:
        return MotionState(
            dist_m=dists[i + 1],
            speed_mps=0.0,
            status="STOPPED_AT",
            prev_stop_name=stop_name(i + 1),
            next_stop_name=stop_name(i + 2) if i + 2 < n_stops else None,
            next_arrival_sec=int(round(trip.arrivals[i + 2])) if i + 2 < n_stops else None,
        )

    u = max(0.0, min(1.0, (eff_sec - trip.departures[i]) / span))
    seg_dist = max(0.0, dists[i + 1] - dists[i])
    pos_frac, speed_mult = segment_profile(trip.pattern, seg_dist, span, u)
    return MotionState(
        dist_m=dists[i] + pos_frac * seg_dist,
        speed_mps=(seg_dist / span) * speed_mult,
        status="IN_TRANSIT",
        prev_stop_name=stop_name(i),
        next_stop_name=stop_name(i + 1),
        next_arrival_sec=int(round(trip.arrivals[i + 1])),
    )


def scheduled_motion(trip: ActiveTrip) -> tuple[float, float]:
    """Return distance and scheduled speed, respecting stop dwell and S-curve physics."""
    m = motion_details(trip)
    return m.dist_m, m.speed_mps


def progress_for_dist(trip: ActiveTrip, dist_m: float) -> float:
    """Invert S-curve motion_details to map a distance along the pattern to progress_sec."""
    dists = trip.pattern.stop_distances
    n_stops = len(dists)
    if n_stops == 0:
        return 0.0
    if dist_m <= dists[0]:
        return max(0.0, trip.departures[0] - trip.start_sec)
    if dist_m >= dists[-1]:
        return max(0.0, trip.end_sec - trip.start_sec)

    for i in range(n_stops - 1):
        if dist_m <= dists[i + 1]:
            seg_dist = dists[i + 1] - dists[i]
            span = trip.arrivals[i + 1] - trip.departures[i]
            if seg_dist <= 0 or span <= 0:
                return max(0.0, trip.arrivals[i + 1] - trip.start_sec)
            target_frac = max(0.0, min(1.0, (dist_m - dists[i]) / seg_dist))
            lo, hi = 0.0, 1.0
            for _ in range(20):
                mid = 0.5 * (lo + hi)
                pos_frac, _ = segment_profile(trip.pattern, seg_dist, span, mid)
                if pos_frac < target_frac:
                    lo = mid
                else:
                    hi = mid
            u = 0.5 * (lo + hi)
            eff_sec = trip.departures[i] + u * span
            return max(0.0, eff_sec - trip.start_sec)
    return max(0.0, trip.end_sec - trip.start_sec)


def adopt_live_state(trip: ActiveTrip, live_state: VehicleState, now: datetime) -> None:
    """Sync trip progress and delay from a higher-priority live_gps/crowd observation."""
    target_progress = progress_for_dist(trip, live_state.dist_m)
    trip.progress_sec = max(trip.progress_sec, target_progress)
    trip.delay_sec = max(-120.0, min(2700.0, float(live_state.delay_sec)))
    trip.carryover_active = True
    trip.last_at = now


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
        if trip.carryover_active and alpha <= 1.0:
            next_delay = trip.delay_sec * exp(-dt / CARRYOVER_TAU_SEC)
            if abs(next_delay) < 0.5:
                next_delay = 0.0
                trip.carryover_active = False
        else:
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

    motion = motion_details(trip)
    lon, lat, bearing = interpolate_on_pattern(
        trip.pattern.coords, trip.pattern.cum_dist_m, motion.dist_m
    )
    adjusted = trip.traffic_weight > 0 and (has_traffic or alpha != 1 or trip.delay_sec != 0)

    if trip.service_day is not None:
        midnight = datetime.combine(trip.service_day, datetime.min.time(), WIB)
        now_sec_wib = (now.astimezone(WIB) - midnight).total_seconds()
    else:
        now_sec_wib = trip.start_sec + trip.progress_sec + trip.delay_sec

    eta_next_stop_sec: int | None = None
    if motion.next_arrival_sec is not None:
        eta_next_stop_sec = max(0, int(round(motion.next_arrival_sec + trip.delay_sec - now_sec_wib)))

    actual_speed = 0.0 if motion.status == "STOPPED_AT" else motion.speed_mps / factor

    return VehicleState(
        **trip.schedule,
        vehicle_id=trip.vehicle_id,
        route_id=trip.route_id,
        pattern_id=trip.pattern.pattern_id,
        lat=lat,
        lon=lon,
        bearing=bearing,
        speed_mps=actual_speed,
        delay_sec=trip.delay_sec,
        source="schedule_traffic_sim" if adjusted else "schedule_sim",
        confidence=0.55 if adjusted and has_traffic else 0.35,
        grid=grid_key(lon, lat),
        updated_at=now,
        mode_category=trip.mode_category,
        train_number=trip.train_number,
        headsign=trip.headsign,
        car_count=max(1, int(trip.car_count)),
        car_count_verified=trip.car_count_verified,
        car_length_m=max(1.0, float(trip.car_length_m)),
        dist_m=max(0.0, motion.dist_m),
        status=motion.status,
        prev_stop_name=motion.prev_stop_name,
        next_stop_name=motion.next_stop_name,
        next_arrival_sec=motion.next_arrival_sec,
        eta_next_stop_sec=eta_next_stop_sec,
    )


class ScheduleIndex:
    """Compile once; rebuild the small service-day event queue at midnight."""

    def __init__(self, data: dict, *, trusted_only: bool = False):
        if trusted_only:
            data = audited_schedule_data(data)
        route_meta: dict[str, dict] = {r["route_id"]: r for r in data["routes"]}
        self.trusted_only = trusted_only
        self.windows = {rid: trusted_schedule_window(route) for rid, route in route_meta.items()} if trusted_only else {}
        self.schedule_by_route = {rid: vehicle_schedule(route) for rid, route in route_meta.items()}
        self.dated_routes = dated_snapshot_routes(data)
        self.schedule_by_trip = {}
        self.routes_by_id = route_meta
        stop_names_by_id: dict[str, str] = {
            s["stop_id"]: s["name"] for s in data.get("stops", [])
        }
        maps: dict[str, list] = {}
        for m in data["corridor_map"]:
            maps.setdefault(m["pattern_id"], []).append(
                (m["start_dist_m"], m["end_dist_m"], m["corridor_id"])
            )
        patterns = {
            p["pattern_id"]: PatternData(
                p["pattern_id"],
                [tuple(c) for c in p["coords"]],
                p["cum_dist_m"],
                [s["stop_dist_m"] for s in p["stops"]],
                maps.get(p["pattern_id"], []),
                [stop_names_by_id.get(s["stop_id"], s["stop_id"]) for s in p["stops"]],
                p.get("max_estimated_speed_mps"),
            )
            for p in data["patterns"]
        }
        times: dict[str, list] = {}
        for s in data["stop_times"]:
            times.setdefault(s["trip_id"], []).append(s)
        from backend.kci_timing import kci_calls
        pattern_refs = {p["pattern_id"]: p["stops"] for p in data["patterns"]}
        self.templates = []
        self.fixed_service_dates = {}
        for t in data["trips"]:
            planned = planned_trip_schedule(route_meta.get(t["route_id"],{}), t)
            if planned:
                self.schedule_by_trip[t["trip_id"]] = vehicle_schedule(planned[0])
            if t.get("service_date") is not None:
                self.fixed_service_dates[t["trip_id"]] = iso_date(t["service_date"])
            st = sorted(times.get(t["trip_id"], []), key=lambda s: s["stop_seq"])
            p = patterns[t["pattern_id"]]
            rm = route_meta.get(t["route_id"], {})
            if len(st) >= 2 and len(st) == len(p.stop_distances):
                if t.get("kci_row"):
                    st = kci_calls(t, st, pattern_refs[t["pattern_id"]], p.max_estimated_speed_mps)
                    if "staging_sec" in st[0]:
                        t = {**t, "start_sec": st[0]["staging_sec"]}
                mode_raw = rm.get("mode_category", "mixed")
                mode_cat: ModeCategory = mode_raw if mode_raw in ("rail", "brt", "mixed") else "mixed"
                self.templates.append(
                    (
                        t,
                        p,
                        float(rm.get("traffic_weight", 0.0)),
                        mode_cat,
                        [s["arrival_sec"] for s in st],
                        [s["departure_sec"] for s in st],
                    )
                )
        self.max_day = max((t["end_sec"] // 86400 for t in data["trips"]), default=0)
        self.day: date | None = None
        self.events: list[tuple] = []
        self.cursor = 0
        self.started: set[tuple[date, str]] = set()

    def due(self, now: datetime) -> list[ActiveTrip]:
        now = now.astimezone(WIB)
        if self.day != now.date():
            self.day = now.date()
            self.started = {
                (day, tid)
                for day, tid in self.started
                if day >= now.date() - timedelta(days=self.max_day)
            }
            self.events = []
            for offset in range(self.max_day + 1):
                day = now.date() - timedelta(days=offset)
                midnight = datetime.combine(day, datetime.min.time(), WIB)
                for t, p, weight, mode_cat, arrivals, departures in self.templates:
                    if "gapeka_plan" in t:
                        if not planned_day_allowed(self.routes_by_id.get(t["route_id"],{}),t,day,self.dated_routes):
                            continue
                    elif self.trusted_only:
                        window = self.windows.get(t["route_id"])
                        if not window or not window[0] <= day <= window[1]:
                            continue
                    fixed = self.fixed_service_dates.get(t["trip_id"])
                    if fixed is not None and fixed != day:
                        continue
                    if t["service_mask"] & (1 << day.weekday()):
                        start = midnight + timedelta(seconds=t["start_sec"])
                        self.events.append((start, day, t, p, weight, mode_cat, arrivals, departures))
            self.events.sort(key=lambda x: x[0])
            self.cursor = 0
        result = []
        while self.cursor < len(self.events) and self.events[self.cursor][0] <= now:
            start, day, t, p, weight, mode_cat, arrivals, departures = self.events[self.cursor]
            self.cursor += 1
            elapsed = (now - start).total_seconds()
            key = (day, t["trip_id"])
            if key in self.started or elapsed > t["end_sec"] - t["start_sec"]:
                continue
            self.started.add(key)
            result.append(
                ActiveTrip(
                    f'{day}:{t["trip_id"]}',
                    t["route_id"],
                    p,
                    weight,
                    arrivals,
                    departures,
                    t["start_sec"],
                    t["end_sec"],
                    progress_sec=elapsed,
                    last_at=now,
                    mode_category=mode_cat,
                    train_number=t.get("train_number"),
                    headsign=t.get("headsign"),
                    car_count=int(t.get("car_count") or 1),
                    car_count_verified=has_verified_car_count(t),
                    car_length_m=float(t.get("car_length_m") or 20.0),
                    service_day=day,
                    schedule=self.schedule_by_trip.get(t["trip_id"],self.schedule_by_route.get(t["route_id"], {})),
                )
            )
        return result


def active_trips(data: dict, now: datetime) -> list[ActiveTrip]:
    return ScheduleIndex(data).due(now)


def flush_to_redis(
    store: Store, states: list[VehicleState], live_override_ids: set[str] | None = None
) -> int:
    # Redis also checks vehicles:live_trips atomically during flush.
    overrides = live_override_ids or set()
    return store.flush([s for s in states if s.vehicle_id not in overrides])


def load_snapshots(path: str, include_rest: bool = True) -> dict:
    import json
    from pathlib import Path

    root = Path(path)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    data: dict = {}
    names = ("core", "patterns", "rest") if include_rest else ("core", "patterns")
    for name in names:
        filename = manifest.get("files", {}).get(name)
        if filename:
            data.update(json.loads((root / filename).read_text(encoding="utf-8")))
    return data


class SimClock:
    """Dev-only clock override via SIM_TIME_START_WIB (HH:MM[:SS]) and SIM_TIME_SCALE."""

    def __init__(self, start_wib: str = "", scale: float = 1.0):
        self.start_wib = (start_wib or "").strip()
        self.scale = max(0.1, float(scale))
        self.is_overridden = bool(self.start_wib)
        self._anchor_sim: datetime | None = None
        self._anchor_mono: float = 0.0
        if self.is_overridden:
            parts = [int(p) for p in self.start_wib.split(":")]
            if len(parts) not in (2, 3):
                raise ValueError(f"Invalid SIM_TIME_START_WIB (expected HH:MM[:SS]): {start_wib!r}")
            hh, mm = parts[0], parts[1]
            ss = parts[2] if len(parts) == 3 else 0
            today = datetime.now(WIB).date()
            self._anchor_sim = datetime(today.year, today.month, today.day, hh, mm, ss, tzinfo=WIB)
            self._anchor_mono = time.monotonic()

    def now(self) -> datetime:
        if not self.is_overridden or self._anchor_sim is None:
            return datetime.now(WIB)
        elapsed = (time.monotonic() - self._anchor_mono) * self.scale
        return self._anchor_sim + timedelta(seconds=elapsed)


def main() -> None:
    settings = Settings()
    clock = SimClock(settings.sim_time_start_wib, settings.sim_time_scale)
    if os.getenv("SIM_USE_SNAPSHOTS") == "1":
        data = load_snapshots(str(settings.static_dir))
    else:
        from backend.database import load_data

        data = load_data(settings.database_url)
    store = RedisStore(settings.redis_url)
    schedule = ScheduleIndex(data, trusted_only=settings.require_trusted_schedules)
    del data  # The compiled index owns everything needed for simulation.
    active: list[ActiveTrip] = []
    if clock.is_overridden:
        logging.info("Dev clock override active: start=%s scale=%.2fx", settings.sim_time_start_wib, clock.scale)
    tick_sleep = TICK_SECONDS / min(clock.scale, 10.0) if clock.is_overridden else TICK_SECONDS
    while True:
        now = clock.now()
        active.extend(schedule.due(now))
        try:
            traffic = store.traffic()
            existing = store.get_states([t.vehicle_id for t in active])
        except RedisError as exc:
            logging.warning("Traffic state unavailable: %s", exc)
            time.sleep(tick_sleep)
            continue
        states = []
        remaining = []
        for trip in active:
            live = existing.get(trip.vehicle_id)
            if live is not None and SOURCE_RANK[live.source] > 2:
                adopt_live_state(trip, live, now)
                remaining.append(trip)
                continue
            state = step_trip(trip, now, traffic)
            if state is not None:
                states.append(state)
                remaining.append(trip)
        active = remaining
        try:
            flush_to_redis(store, states)
            store.set_sim_time(now.isoformat() if clock.is_overridden else None)
        except RedisError as exc:
            logging.warning("Vehicle state unavailable: %s", exc)
        time.sleep(tick_sleep)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
