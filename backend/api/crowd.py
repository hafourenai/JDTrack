"""Crowdsourced real-time tracking endpoint (POST / DELETE /api/crowd/ping)."""
from __future__ import annotations

import statistics
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.geometry import interpolate_on_pattern, project_point_with_offset
from backend.models import ModeCategory, VehicleState
from backend.store import RedisError, Store, grid_key
from backend.workers.transit_simulator import (
    ActiveTrip,
    PatternData,
    load_snapshots,
    motion_details,
    progress_for_dist,
)

WIB = ZoneInfo("Asia/Jakarta")
MAX_ACCURACY_M = 80.0
MAX_ROUTE_OFFSET_M = 75.0
MAX_SPEED_RAIL_MPS = 40.0
MAX_SPEED_ROAD_MPS = 30.0


class CrowdPingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=4, max_length=64)
    vehicle_id: str = Field(min_length=1, max_length=128)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(ge=0)
    speed_mps: float | None = Field(default=None, ge=0)
    bearing: float | None = Field(default=None, ge=0, le=360)
    timestamp: datetime | None = None


class CrowdIndex:
    """In-memory pattern & schedule lookup for map-matching and delay computation."""

    def __init__(self, data: dict[str, Any] | None = None):
        self.patterns: dict[str, PatternData] = {}
        self.trips: dict[str, dict[str, Any]] = {}
        self.stop_times: dict[str, list[dict[str, Any]]] = {}
        self.routes: dict[str, dict[str, Any]] = {}
        if data:
            self.load(data)

    def load(self, data: dict[str, Any]) -> None:
        self.routes = {r["route_id"]: r for r in data.get("routes", [])}
        stop_names = {s["stop_id"]: s["name"] for s in data.get("stops", [])}
        for p in data.get("patterns", []):
            self.patterns[p["pattern_id"]] = PatternData(
                p["pattern_id"],
                [tuple(c) for c in p["coords"]],
                p["cum_dist_m"],
                [s["stop_dist_m"] for s in p["stops"]],
                [],
                [stop_names.get(s["stop_id"], s["stop_id"]) for s in p["stops"]],
            )
        self.trips = {t["trip_id"]: t for t in data.get("trips", [])}
        times: dict[str, list[dict[str, Any]]] = {}
        for s in data.get("stop_times", []):
            times.setdefault(s["trip_id"], []).append(s)
        self.stop_times = {
            tid: sorted(rows, key=lambda x: x["stop_seq"]) for tid, rows in times.items()
        }


def _load_crowd_index(static_dir: Path, transit_data: dict[str, Any] | None) -> CrowdIndex:
    if transit_data is not None:
        return CrowdIndex(transit_data)
    manifest = static_dir / "manifest.json"
    if manifest.is_file():
        try:
            return CrowdIndex(load_snapshots(str(static_dir), include_rest=False))
        except Exception:
            pass
    return CrowdIndex()


def _effective_now(store: Store) -> datetime:
    sim_ts = store.sim_time()
    if sim_ts:
        try:
            return datetime.fromisoformat(sim_ts).astimezone(WIB)
        except ValueError:
            pass
    return datetime.now(WIB)


def _parse_service_day(vehicle_id: str, fallback: date) -> date:
    prefix = vehicle_id.split(":", 1)[0]
    try:
        return date.fromisoformat(prefix)
    except ValueError:
        return fallback


def create_crowd_router(
    store: Store,
    static_dir: Path,
    transit_data: dict[str, Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/crowd", tags=["crowd"])
    index = _load_crowd_index(static_dir, transit_data)

    @router.post("/ping")
    def post_crowd_ping(req: CrowdPingRequest) -> dict[str, Any]:
        try:
            if not store.check_crowd_rate_limit(req.session_id, min_interval_sec=4.0):
                raise HTTPException(429, "Rate limit exceeded (max 1 ping per 4 seconds)")

            active_map = store.get_states([req.vehicle_id])
            current = active_map.get(req.vehicle_id)
            if current is None:
                raise HTTPException(404, "Vehicle is not currently active")

            if req.accuracy_m > MAX_ACCURACY_M:
                raise HTTPException(422, f"GPS accuracy {req.accuracy_m:.1f}m exceeds {MAX_ACCURACY_M:.0f}m")

            pattern = index.patterns.get(current.pattern_id)
            if pattern is None:
                raise HTTPException(404, "Route pattern geometry not available")

            route_meta = index.routes.get(current.route_id, {})
            mode_cat: ModeCategory = (
                current.mode_category
                if current.mode_category in ("rail", "brt", "mixed")
                else (
                    route_meta.get("mode_category", "mixed")
                    if route_meta.get("mode_category") in ("rail", "brt", "mixed")
                    else "mixed"
                )
            )
            max_speed = MAX_SPEED_RAIL_MPS if mode_cat == "rail" else MAX_SPEED_ROAD_MPS
            if req.speed_mps is not None and req.speed_mps > max_speed:
                raise HTTPException(422, f"Speed {req.speed_mps:.1f} m/s exceeds limit {max_speed:.0f} m/s")

            dist_m, offset_m, _, _ = project_point_with_offset(
                pattern.coords, pattern.cum_dist_m, (req.lon, req.lat)
            )
            if offset_m > MAX_ROUTE_OFFSET_M:
                raise HTTPException(
                    422,
                    f"Position is {offset_m:.1f}m away from route (max {MAX_ROUTE_OFFSET_M:.0f}m)",
                )

            now_wib = _effective_now(store)
            ping_speed = float(req.speed_mps) if req.speed_mps is not None else float(current.speed_mps)
            pings = store.upsert_crowd_ping(
                req.vehicle_id,
                req.session_id,
                {
                    "dist_m": dist_m,
                    "speed_mps": ping_speed,
                    "ts": now_wib.isoformat(),
                },
                ttl_sec=45,
            )
            riders = len(pings)
            median_dist = float(statistics.median(p["dist_m"] for p in pings))
            median_speed = float(statistics.median(p["speed_mps"] for p in pings))
            confidence = 0.78 if riders == 1 else (0.85 if riders == 2 else 0.92)

            lon, lat, bearing = interpolate_on_pattern(
                pattern.coords, pattern.cum_dist_m, median_dist
            )
            delay_sec = current.delay_sec
            status = current.status
            prev_stop_name = current.prev_stop_name
            next_stop_name = current.next_stop_name
            next_arrival_sec = current.next_arrival_sec
            eta_next_stop_sec = current.eta_next_stop_sec

            raw_trip_id = req.vehicle_id.split(":", 1)[1] if ":" in req.vehicle_id else req.vehicle_id
            trip_meta = index.trips.get(raw_trip_id)
            st_rows = index.stop_times.get(raw_trip_id, [])
            if trip_meta and len(st_rows) >= 2 and len(st_rows) == len(pattern.stop_distances):
                service_day = _parse_service_day(req.vehicle_id, now_wib.date())
                midnight = datetime.combine(service_day, datetime.min.time(), WIB)
                now_sec_wib = (now_wib - midnight).total_seconds()
                active_trip = ActiveTrip(
                    vehicle_id=req.vehicle_id,
                    route_id=current.route_id,
                    pattern=pattern,
                    traffic_weight=0.0,
                    arrivals=[float(s["arrival_sec"]) for s in st_rows],
                    departures=[float(s["departure_sec"]) for s in st_rows],
                    start_sec=float(trip_meta["start_sec"]),
                    end_sec=float(trip_meta["end_sec"]),
                    mode_category=mode_cat,
                    service_day=service_day,
                )
                active_trip.progress_sec = progress_for_dist(active_trip, median_dist)
                sched_sec = active_trip.start_sec + active_trip.progress_sec
                delay_sec = max(-120.0, min(2700.0, now_sec_wib - sched_sec))
                motion = motion_details(active_trip)
                status = motion.status
                prev_stop_name = motion.prev_stop_name
                next_stop_name = motion.next_stop_name
                next_arrival_sec = motion.next_arrival_sec
                if motion.next_arrival_sec is not None:
                    eta_next_stop_sec = max(
                        0, int(round(motion.next_arrival_sec + delay_sec - now_sec_wib))
                    )

            updated = VehicleState(
                vehicle_id=current.vehicle_id,
                route_id=current.route_id,
                pattern_id=current.pattern_id,
                lat=lat,
                lon=lon,
                bearing=bearing % 360.0,
                speed_mps=max(0.0, median_speed),
                delay_sec=delay_sec,
                **current.model_dump(include={k for k in VehicleState.model_fields if k.startswith("schedule_")}),
                source="crowd",
                confidence=confidence,
                grid=grid_key(lon, lat),
                updated_at=now_wib,
                mode_category=mode_cat,
                train_number=current.train_number,
                headsign=current.headsign,
                car_count=current.car_count,
                car_count_verified=current.car_count_verified,
                car_length_m=current.car_length_m,
                dist_m=max(0.0, median_dist),
                status=status,
                prev_stop_name=prev_stop_name,
                next_stop_name=next_stop_name,
                next_arrival_sec=next_arrival_sec,
                eta_next_stop_sec=eta_next_stop_sec,
            )
            flushed = store.flush([updated], ttl_sec=60)
            return {
                "accepted": True,
                "vehicle_id": req.vehicle_id,
                "riders": riders,
                "dist_m": round(median_dist, 1),
                "offset_m": round(offset_m, 1),
                "delay_sec": round(delay_sec, 1),
                "confidence": confidence,
                "applied": flushed > 0,
            }
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc

    @router.delete("/ping/{vehicle_id}")
    def delete_crowd_ping(vehicle_id: str, session_id: str = Query(min_length=4, max_length=64)) -> dict[str, Any]:
        try:
            remaining = store.delete_crowd_ping(vehicle_id, session_id)
            return {
                "removed": True,
                "vehicle_id": vehicle_id,
                "remaining_riders": len(remaining),
            }
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc

    return router
