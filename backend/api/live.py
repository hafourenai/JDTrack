"""Bounded WebSocket fan-out. Each client retains only its latest tick notification."""
import asyncio
import logging
import math
import time
from contextlib import suppress

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from backend.models import VehicleState, ViewMessage
from backend.schedule import SNAPSHOT_PREFIXES, trusted_vehicle_state
from backend.store import GRID, RedisError, Store

log = logging.getLogger(__name__)
MAX_VEHICLES = 1000


def quantize_bbox(b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    w, s, e, n = b
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("Invalid bbox")
    q = (round(math.floor(round(w / GRID, 9)) * GRID, 8),
         round(math.floor(round(s / GRID, 9)) * GRID, 8),
         round(math.ceil(round(e / GRID, 9)) * GRID, 8),
         round(math.ceil(round(n / GRID, 9)) * GRID, 8))
    if q[2] - q[0] > 0.50000001 or q[3] - q[1] > 0.50000001:
        raise ValueError("Quantized bbox exceeds 0.5 degrees")
    return q


class TickHub:
    def __init__(self, limit: int):
        self.limit = limit
        self.queues: set[asyncio.Queue[None]] = set()
        self.snapshots: dict[tuple[float, float, float, float], asyncio.Task] = {}

    def register(self) -> asyncio.Queue[None] | None:
        if len(self.queues) >= self.limit:
            return None
        queue: asyncio.Queue[None] = asyncio.Queue(maxsize=1)
        self.queues.add(queue)
        return queue

    def notify(self) -> None:
        self.snapshots.clear()
        for queue in self.queues:
            if queue.empty():
                queue.put_nowait(None)

    async def snapshot(self, store: Store, bbox: tuple[float, float, float, float]) -> list[VehicleState]:
        task = self.snapshots.get(bbox)
        if task is None:
            if len(self.snapshots) >= self.limit:
                return await asyncio.to_thread(store.snapshot, bbox)
            task = asyncio.create_task(asyncio.to_thread(store.snapshot, bbox))
            self.snapshots[bbox] = task
        try:
            return await asyncio.shield(task)
        except Exception:
            if self.snapshots.get(bbox) is task:
                self.snapshots.pop(bbox, None)
            raise

    async def listen(self, url: str) -> None:
        import redis.asyncio as aioredis
        client = aioredis.Redis.from_url(url, socket_connect_timeout=2)
        try:
            while True:
                try:
                    async with client.pubsub() as pubsub:
                        await pubsub.subscribe("vehicles:tick")
                        async for message in pubsub.listen():
                            if message["type"] == "message":
                                self.notify()
                except Exception as exc:
                    log.warning("Tick subscription failed: %s", exc)
                    await asyncio.sleep(3)
        finally:
            await client.aclose()


def fleet_counts(store: Store, *, trusted_only: bool = False) -> dict:
    states = store.all_states()
    if trusted_only:
        states = [s for s in states if trusted_vehicle_state(s)]
    counts: dict[str, int] = {}
    by_route: dict[str, dict[str, int]] = {}
    for state in states:
        counts[state.source] = counts.get(state.source, 0) + 1
        route = by_route.setdefault(state.route_id, {"live": 0, "est": 0})
        bucket = "live" if state.source in ("live_gps", "crowd") else "est"
        route[bucket] += 1
    return {
        "active_vehicles": len(states),
        "counts_by_source": counts,
        "counts_by_telemetry": {
            "live_gps": counts.get("live_gps", 0),
            "crowd_report": counts.get("crowd", 0),
            "schedule_estimated": counts.get("schedule_sim", 0),
            "schedule_traffic_estimated": counts.get("schedule_traffic_sim", 0),
        },
        "counts_by_route": by_route,
    }


def feed_summary(store: Store, counts: dict | None = None, *, trusted_only: bool = False) -> dict:
    if counts is None:
        counts = fleet_counts(store, trusted_only=trusted_only)
    return {
        **counts,
        "connected": store.feed_connected(),
        "stream_active": bool(counts["active_vehicles"]) and store.stream_active(),
    }


def signature(s: VehicleState) -> dict:
    return s.model_dump(mode="json", exclude={"updated_at"})


def limit_vehicle_states(states: list[VehicleState]) -> list[VehicleState]:
    """On an overfull dated-schedule viewport, keep live telemetry and dated trains visible."""
    if len(states) <= MAX_VEHICLES or not any(
        state.schedule_provenance in SNAPSHOT_PREFIXES for state in states
    ):
        return states[:MAX_VEHICLES]
    def priority(state: VehicleState) -> tuple[int, str]:
        if state.source in ("live_gps", "crowd"):
            return 0, state.vehicle_id
        if state.schedule_provenance in SNAPSHOT_PREFIXES:
            return 1, state.vehicle_id
        return 2, state.vehicle_id
    return sorted(states, key=priority)[:MAX_VEHICLES]


async def serve_live(ws: WebSocket, store: Store, hub: TickHub, version: str, *, trusted_only: bool = False) -> None:
    queue = hub.register()
    if queue is None:
        await ws.close(code=1013)
        return
    receive: asyncio.Task | None = None
    tick: asyncio.Task | None = None
    bbox: tuple[float, float, float, float] | None = None
    previous: dict[str, dict] = {}
    last_view_at = 0.0

    async def send(message: dict) -> None:
        await asyncio.wait_for(ws.send_json(message), timeout=5)

    try:
        await ws.accept()
        await send({"type": "hello", "protocol_version": 1, "static_version": version})
        await send({"type": "feed", **await asyncio.to_thread(feed_summary, store, trusted_only=trusted_only)})
        receive = asyncio.create_task(ws.receive_json())
        tick = asyncio.create_task(queue.get())
        while True:
            done, _ = await asyncio.wait((receive, tick), return_when=asyncio.FIRST_COMPLETED)
            if receive in done:
                try:
                    view = ViewMessage.model_validate(receive.result())
                    new_bbox = quantize_bbox(view.bbox)
                    if new_bbox != bbox:
                        if time.monotonic() - last_view_at < 0.2:
                            await send({"type": "error", "code": "view_rate_limited"})
                            receive = asyncio.create_task(ws.receive_json())
                            continue
                        last_view_at = time.monotonic()
                        bbox = new_bbox
                        states = await hub.snapshot(store, bbox)
                        if trusted_only:
                            states = [s for s in states if trusted_vehicle_state(s)]
                        limited = limit_vehicle_states(states)
                        previous = {s.vehicle_id: signature(s) for s in limited}
                        await send({"type": "snap", "bbox": bbox, "vehicles": [
                            s.model_dump(mode="json") for s in limited], "truncated": len(states) > MAX_VEHICLES})
                except (ValidationError, ValueError):
                    await send({"type": "error", "code": "invalid_view"})
                receive = asyncio.create_task(ws.receive_json())
            if tick in done:
                tick.result()
                tick = asyncio.create_task(queue.get())
                if bbox is None:
                    await send({"type": "tick"})
                if bbox is not None:
                    states = await hub.snapshot(store, bbox)
                    if trusted_only:
                        states = [s for s in states if trusted_vehicle_state(s)]
                    limited = limit_vehicle_states(states)
                    current = {s.vehicle_id: signature(s) for s in limited}
                    changed = [s.model_dump(mode="json") for s in limited
                               if previous.get(s.vehicle_id) != current[s.vehicle_id]]
                    removed = sorted(previous.keys() - current.keys())
                    previous = current
                    await send({"type": "delta", "vehicles": changed, "removed": removed,
                                "truncated": len(states) > MAX_VEHICLES})
    except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError, RedisError):
        pass
    finally:
        hub.queues.discard(queue)
        for task in (receive, tick):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task
        with suppress(WebSocketDisconnect, RuntimeError):
            await ws.close()
