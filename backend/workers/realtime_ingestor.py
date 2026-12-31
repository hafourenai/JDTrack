"""Modular real-time feed ingestor (GTFS-RT & station-delay adapters) for JDTrack."""
from __future__ import annotations

import json
import logging
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from backend.logging_security import configure_http_logging

from backend.config import Settings
from backend.geometry import interpolate_on_pattern, locate_stop
from backend.models import ModeCategory, VehicleState, has_verified_car_count
from backend.schedule import vehicle_schedule
from backend.store import RedisError, RedisStore, Store, grid_key
from backend.workers.transit_simulator import (
    ActiveTrip,
    PatternData,
    motion_details,
    progress_for_dist,
)

WIB = ZoneInfo("Asia/Jakarta")
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Observation:
    observed_at: datetime
    trip_id: str | None = None
    train_number: str | None = None
    lat: float | None = None
    lon: float | None = None
    bearing: float | None = None
    speed_mps: float | None = None
    last_stop_name: str | None = None
    delay_sec: float = 0.0
    confidence: float = 0.94


@dataclass(frozen=True)
class TripTemplate:
    trip: dict[str, Any]
    pattern: PatternData
    arrivals: list[float]
    departures: list[float]
    mode_category: ModeCategory


class TripResolver:
    """Resolve operator trip_id or train_number to a service-day ActiveTrip."""

    def __init__(self, data: dict[str, Any]):
        route_meta: dict[str, dict] = {r["route_id"]: r for r in data.get("routes", [])}
        self.schedule_by_route = {rid: vehicle_schedule(row) for rid, row in route_meta.items()}
        stop_names: dict[str, str] = {
            s["stop_id"]: s["name"] for s in data.get("stops", [])
        }
        maps: dict[str, list] = {}
        for m in data.get("corridor_map", []):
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
                [stop_names.get(s["stop_id"], s["stop_id"]) for s in p["stops"]],
            )
            for p in data.get("patterns", [])
        }
        times: dict[str, list] = {}
        for s in data.get("stop_times", []):
            times.setdefault(s["trip_id"], []).append(s)

        self.by_trip_id: dict[str, TripTemplate] = {}
        self.by_base_trip_id: dict[str, list[TripTemplate]] = {}
        self.by_train_number: dict[str, list[TripTemplate]] = {}

        for t in data.get("trips", []):
            st = sorted(times.get(t["trip_id"], []), key=lambda s: s["stop_seq"])
            p = patterns.get(t["pattern_id"])
            if p is None or len(st) < 2 or len(st) != len(p.stop_distances):
                continue
            rm = route_meta.get(t["route_id"], {})
            mode_raw = rm.get("mode_category", "mixed")
            mode_cat: ModeCategory = mode_raw if mode_raw in ("rail", "brt", "mixed") else "mixed"
            tpl = TripTemplate(
                trip=t,
                pattern=p,
                arrivals=[float(s["arrival_sec"]) for s in st],
                departures=[float(s["departure_sec"]) for s in st],
                mode_category=mode_cat,
            )
            self.by_trip_id[t["trip_id"]] = tpl
            base_id = t["trip_id"].split("@", 1)[0]
            self.by_base_trip_id.setdefault(base_id, []).append(tpl)
            tn = t.get("train_number")
            if tn:
                self.by_train_number.setdefault(str(tn).strip().upper(), []).append(tpl)

    def _pick_active_day(
        self, candidates: list[TripTemplate], now: datetime
    ) -> tuple[TripTemplate, date] | None:
        now_wib = now.astimezone(WIB)
        best: tuple[float, TripTemplate, date] | None = None
        for offset in (0, 1):
            day = now_wib.date() - timedelta(days=offset)
            midnight = datetime.combine(day, datetime.min.time(), WIB)
            sec = (now_wib - midnight).total_seconds()
            bit = 1 << day.weekday()
            for tpl in candidates:
                t = tpl.trip
                if not (t["service_mask"] & bit):
                    continue
                if t["start_sec"] - 300 <= sec <= t["end_sec"] + 2700:
                    dist_to_window = abs(sec - 0.5 * (t["start_sec"] + t["end_sec"]))
                    if best is None or dist_to_window < best[0]:
                        best = (dist_to_window, tpl, day)
        if best is not None:
            return best[1], best[2]
        return None

    def resolve(self, obs: Observation, now: datetime) -> tuple[TripTemplate, date] | None:
        if obs.trip_id:
            if obs.trip_id in self.by_trip_id:
                res = self._pick_active_day([self.by_trip_id[obs.trip_id]], now)
                if res is not None:
                    return res
            base = obs.trip_id.split("@", 1)[0]
            if base in self.by_base_trip_id:
                res = self._pick_active_day(self.by_base_trip_id[base], now)
                if res is not None:
                    return res
        if obs.train_number:
            cands = self.by_train_number.get(obs.train_number.strip().upper(), [])
            if cands:
                return self._pick_active_day(cands, now)
        return None


class FeedAdapter(ABC):
    @abstractmethod
    def poll(self, now: datetime) -> list[Observation]:
        """Fetch and parse live observations, raising on transport failure."""


class GtfsRtAdapter(FeedAdapter):
    """GTFS-Realtime adapter supporting Protobuf (if installed) and JSON feeds."""

    def __init__(
        self,
        url: str | None = None,
        fetch_bytes: Callable[[], bytes] | None = None,
        client: httpx.Client | None = None,
    ):
        self.url = url
        self._fetch_bytes = fetch_bytes
        self._client = client or (httpx.Client(timeout=5.0) if url else None)

    def _get_payload(self) -> bytes:
        if self._fetch_bytes is not None:
            return self._fetch_bytes()
        if not self.url or self._client is None:
            raise ValueError("GtfsRtAdapter requires url or fetch_bytes")
        resp = self._client.get(self.url)
        resp.raise_for_status()
        return resp.content

    def poll(self, now: datetime) -> list[Observation]:
        raw = self._get_payload()
        stripped = raw.lstrip()
        if stripped.startswith(b"{"):
            return self._parse_json(json.loads(raw.decode("utf-8")), now)
        return self._parse_protobuf(raw, now)

    def _parse_json(self, doc: dict[str, Any], now: datetime) -> list[Observation]:
        obs: list[Observation] = []
        for ent in doc.get("entity", []):
            if "vehicle" in ent:
                v = ent["vehicle"]
                trip = v.get("trip") or {}
                pos = v.get("position") or {}
                if "latitude" not in pos or "longitude" not in pos:
                    continue
                ts = v.get("timestamp")
                observed = datetime.fromtimestamp(int(ts), tz=WIB) if ts else now.astimezone(WIB)
                obs.append(
                    Observation(
                        observed_at=observed,
                        trip_id=trip.get("trip_id"),
                        train_number=(v.get("vehicle") or {}).get("label"),
                        lat=float(pos["latitude"]),
                        lon=float(pos["longitude"]),
                        bearing=float(pos["bearing"]) % 360 if "bearing" in pos else None,
                        speed_mps=float(pos["speed"]) if "speed" in pos else None,
                        delay_sec=float(v.get("delay_sec", 0.0)),
                        confidence=0.95,
                    )
                )
            elif "trip_update" in ent:
                tu = ent["trip_update"]
                trip = tu.get("trip") or {}
                updates = tu.get("stop_time_update") or []
                if not updates:
                    continue
                last_stu = updates[-1]
                arr = last_stu.get("arrival") or last_stu.get("departure") or {}
                delay = float(arr.get("delay", tu.get("delay", 0.0)))
                ts = tu.get("timestamp")
                observed = datetime.fromtimestamp(int(ts), tz=WIB) if ts else now.astimezone(WIB)
                obs.append(
                    Observation(
                        observed_at=observed,
                        trip_id=trip.get("trip_id"),
                        train_number=(tu.get("vehicle") or {}).get("label"),
                        last_stop_name=last_stu.get("stop_name") or last_stu.get("stop_id"),
                        delay_sec=delay,
                        confidence=0.91,
                    )
                )
        return obs

    def _parse_protobuf(self, raw: bytes, now: datetime) -> list[Observation]:
        try:
            from google.transit import gtfs_realtime_pb2  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "gtfs-realtime-bindings is required for binary GTFS-RT Protobuf feeds"
            ) from exc

        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(raw)
        obs: list[Observation] = []
        for ent in feed.entity:
            if ent.HasField("vehicle") and ent.vehicle.HasField("position"):
                v = ent.vehicle
                pos = v.position
                ts = v.timestamp if v.HasField("timestamp") else 0
                observed = datetime.fromtimestamp(ts, tz=WIB) if ts else now.astimezone(WIB)
                obs.append(
                    Observation(
                        observed_at=observed,
                        trip_id=v.trip.trip_id or None,
                        train_number=v.vehicle.label or None,
                        lat=float(pos.latitude),
                        lon=float(pos.longitude),
                        bearing=float(pos.bearing) % 360 if pos.HasField("bearing") else None,
                        speed_mps=float(pos.speed) if pos.HasField("speed") else None,
                        confidence=0.95,
                    )
                )
            elif ent.HasField("trip_update") and ent.trip_update.stop_time_update:
                tu = ent.trip_update
                last_stu = tu.stop_time_update[-1]
                delay = 0.0
                if last_stu.HasField("arrival") and last_stu.arrival.HasField("delay"):
                    delay = float(last_stu.arrival.delay)
                elif last_stu.HasField("departure") and last_stu.departure.HasField("delay"):
                    delay = float(last_stu.departure.delay)
                ts = tu.timestamp if tu.HasField("timestamp") else 0
                observed = datetime.fromtimestamp(ts, tz=WIB) if ts else now.astimezone(WIB)
                obs.append(
                    Observation(
                        observed_at=observed,
                        trip_id=tu.trip.trip_id or None,
                        train_number=tu.vehicle.label or None,
                        last_stop_name=last_stu.stop_id or None,
                        delay_sec=delay,
                        confidence=0.91,
                    )
                )
        return obs


class StationDelayAdapter(FeedAdapter):
    """Adapter for operator feeds reporting last station passed and delay per train number."""

    def __init__(
        self,
        url: str | None = None,
        fetch_json: Callable[[], list[dict[str, Any]]] | None = None,
        client: httpx.Client | None = None,
    ):
        self.url = url
        self._fetch_json = fetch_json
        self._client = client or (httpx.Client(timeout=5.0) if url else None)

    def poll(self, now: datetime) -> list[Observation]:
        if self._fetch_json is not None:
            rows = self._fetch_json()
        elif self.url and self._client is not None:
            resp = self._client.get(self.url)
            resp.raise_for_status()
            rows = resp.json()
        else:
            raise ValueError("StationDelayAdapter requires url or fetch_json")

        obs: list[Observation] = []
        for row in rows:
            ts_raw = row.get("observed_at")
            observed = datetime.fromisoformat(ts_raw).astimezone(WIB) if ts_raw else now.astimezone(WIB)
            obs.append(
                Observation(
                    observed_at=observed,
                    trip_id=row.get("trip_id"),
                    train_number=row.get("train_number"),
                    last_stop_name=row.get("last_stop_name"),
                    delay_sec=float(row.get("delay_sec", 0.0)),
                    confidence=float(row.get("confidence", 0.90)),
                )
            )
        return obs


def observation_to_state(
    obs: Observation, resolver: TripResolver, now: datetime
) -> VehicleState | None:
    """Project a GPS or station-delay Observation onto the trip pattern as a live_gps VehicleState."""
    resolved = resolver.resolve(obs, now)
    if resolved is None:
        return None
    tpl, service_day = resolved
    t = tpl.trip
    p = tpl.pattern
    now_wib = now.astimezone(WIB)
    midnight = datetime.combine(service_day, datetime.min.time(), WIB)
    now_sec_wib = (now_wib - midnight).total_seconds()
    delay_sec = max(-120.0, min(2700.0, float(obs.delay_sec)))

    active_trip = ActiveTrip(
        vehicle_id=f"{service_day}:{t['trip_id']}",
        route_id=t["route_id"],
        pattern=p,
        traffic_weight=0.0,
        arrivals=tpl.arrivals,
        departures=tpl.departures,
        start_sec=float(t["start_sec"]),
        end_sec=float(t["end_sec"]),
        mode_category=tpl.mode_category,
        train_number=t.get("train_number"),
        headsign=t.get("headsign"),
        car_count=int(t.get("car_count") or 1),
        car_count_verified=has_verified_car_count(t),
        car_length_m=float(t.get("car_length_m") or 20.0),
        service_day=service_day,
    )

    if obs.lat is not None and obs.lon is not None:
        dist_m = locate_stop(p.coords, p.cum_dist_m, (obs.lon, obs.lat))
        active_trip.progress_sec = progress_for_dist(active_trip, dist_m)
        motion = motion_details(active_trip)
        lon, lat, pattern_bearing = interpolate_on_pattern(p.coords, p.cum_dist_m, dist_m)
        bearing = obs.bearing if obs.bearing is not None else pattern_bearing
        speed_mps = obs.speed_mps if obs.speed_mps is not None else motion.speed_mps
    else:
        eff_sec = max(active_trip.start_sec, min(active_trip.end_sec, now_sec_wib - delay_sec))
        if obs.last_stop_name:
            target = obs.last_stop_name.strip().lower()
            for idx, name in enumerate(p.stop_names):
                if name.strip().lower() == target:
                    eff_sec = max(eff_sec, tpl.departures[idx])
                    break
        active_trip.progress_sec = max(0.0, eff_sec - active_trip.start_sec)
        motion = motion_details(active_trip)
        dist_m = motion.dist_m
        lon, lat, bearing = interpolate_on_pattern(p.coords, p.cum_dist_m, dist_m)
        speed_mps = motion.speed_mps

    eta_next: int | None = None
    if motion.next_arrival_sec is not None:
        eta_next = max(0, int(round(motion.next_arrival_sec + delay_sec - now_sec_wib)))

    return VehicleState(
        **resolver.schedule_by_route.get(active_trip.route_id, {}),
        vehicle_id=active_trip.vehicle_id,
        route_id=active_trip.route_id,
        pattern_id=p.pattern_id,
        lat=lat,
        lon=lon,
        bearing=bearing % 360.0,
        speed_mps=max(0.0, speed_mps),
        delay_sec=delay_sec,
        source="live_gps",
        confidence=max(0.90, min(0.98, float(obs.confidence))),
        grid=grid_key(lon, lat),
        updated_at=now_wib,
        mode_category=active_trip.mode_category,
        train_number=active_trip.train_number,
        headsign=active_trip.headsign,
        car_count=active_trip.car_count,
        car_count_verified=active_trip.car_count_verified,
        car_length_m=active_trip.car_length_m,
        dist_m=max(0.0, dist_m),
        status=motion.status,
        prev_stop_name=motion.prev_stop_name,
        next_stop_name=motion.next_stop_name,
        next_arrival_sec=motion.next_arrival_sec,
        eta_next_stop_sec=eta_next,
    )


def ingest_once(
    store: Store,
    adapters: list[FeedAdapter],
    resolver: TripResolver,
    now: datetime,
) -> int:
    states: list[VehicleState] = []
    any_ok = False
    for adapter in adapters:
        try:
            observations = adapter.poll(now)
            any_ok = True
        except Exception as exc:
            log.warning("Realtime adapter %s failed: %s", type(adapter).__name__, exc)
            continue
        for obs in observations:
            state = observation_to_state(obs, resolver, now)
            if state is not None:
                states.append(state)

    flushed = store.flush(states) if states else 0
    store.set_feed_connected(any_ok and flushed > 0, ttl_sec=90)
    return flushed


def main() -> None:
    configure_http_logging()
    settings = Settings()
    if os.getenv("SIM_USE_SNAPSHOTS") == "1":
        from backend.workers.transit_simulator import load_snapshots

        data = load_snapshots(str(settings.static_dir))
    else:
        from backend.database import load_data

        data = load_data(settings.database_url)

    resolver = TripResolver(data)
    store = RedisStore(settings.redis_url)
    adapters: list[FeedAdapter] = []
    gtfs_rt_url = os.getenv("GTFS_RT_FEED_URL", "").strip()
    if gtfs_rt_url:
        adapters.append(GtfsRtAdapter(url=gtfs_rt_url))
    station_delay_url = os.getenv("STATION_DELAY_FEED_URL", "").strip()
    if station_delay_url:
        adapters.append(StationDelayAdapter(url=station_delay_url))

    if not adapters:
        log.info("No real-time feed URLs configured; realtime_ingestor staying idle.")
        store.set_feed_connected(False)
        return

    interval = max(5, int(os.getenv("REALTIME_POLL_SEC", "15")))
    while True:
        try:
            ingest_once(store, adapters, resolver, datetime.now(WIB))
        except RedisError as exc:
            log.warning("Redis unavailable in realtime_ingestor: %s", exc)
        time.sleep(interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
