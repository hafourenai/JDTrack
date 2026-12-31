"""Loopback-only JDTrack preview using the real WebSocket protocol and MemoryStore."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
import uvicorn

from backend.api.live import TickHub, feed_summary, serve_live
from backend.store import MemoryStore
from backend.workers.transit_simulator import ScheduleIndex, WIB, load_snapshots, step_trip
from scripts.kci_snapshot_pilot import build_pilot, reviewed_next_day_ids, ROOT


class PreviewSimulation:
    """Only an in-memory simulation; no Redis, DB, GPS or upstream requests."""
    def __init__(self, data: dict, start: datetime):
        self.index = ScheduleIndex(data)
        self.start = start
        self.anchor = monotonic()
        self.store = MemoryStore()
        self.active = {}
        self.service_date = start.date()

    def advance(self, now: datetime) -> None:
        for trip in self.index.due(now):
            if trip.service_day == self.service_date:
                self.active[trip.vehicle_id] = trip
        states = []
        for vehicle_id, trip in list(self.active.items()):
            state = step_trip(trip, now, {})
            if state is None:
                self.active.pop(vehicle_id, None)
            else:
                states.append(state)
        # Remove ended preview trips at this tick, then use the standard MemoryStore
        # flush/tick mechanism. No shared or persisted store exists.
        with self.store.lock:
            keep = {s.vehicle_id for s in states}
            for vid in list(self.store.states):
                if vid not in keep:
                    self.store.states.pop(vid, None)
                    self.store.expiry.pop(vid, None)
                    self.store.locks.pop(vid, None)
            self.store.set_sim_time(now.isoformat())
            self.store.flush(states, ttl_sec=10)

    async def run(self) -> None:
        while True:
            self.advance(self.start + timedelta(seconds=monotonic() - self.anchor))
            await asyncio.sleep(1)


def create_preview_app(data: dict, start: datetime, frontend_port: int = 3011) -> FastAPI:
    ids = {s["stop_id"] for p in data["patterns"] for s in p["stops"]}
    routes = data["routes"]
    stops = [{**s, "routes": [r for r in s.get("routes", []) if r in {x["route_id"] for x in routes}]}
             for s in data["stops"] if s["stop_id"] in ids]
    payloads = {
        "core": {"routes": routes, "stops": stops},
        "patterns": {"patterns": data["patterns"]},
    }
    encoded = {k: json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
               for k, v in payloads.items()}
    version = hashlib.sha256(b"".join(encoded.values())).hexdigest()[:16]
    files = {f"{k}-{version}.json": v for k, v in encoded.items()}
    sim = PreviewSimulation(data, start)
    hub = TickHub(15)

    @asynccontextmanager
    async def lifespan(app):
        loop = asyncio.get_running_loop()
        sim.store.on_tick = lambda: loop.call_soon_threadsafe(hub.notify)
        sim.advance(start)
        task = asyncio.create_task(sim.run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            sim.store.on_tick = None

    app = FastAPI(title="JDTrack KCI local preview", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[
        f"http://127.0.0.1:{frontend_port}", f"http://localhost:{frontend_port}"
    ], allow_methods=["GET"], allow_headers=["*"])

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "kci-preview"}

    @app.get("/api/meta")
    def meta():
        return {**feed_summary(sim.store), "static_version": version,
                "server_time": sim.store.sim_time() or start.isoformat(), "preview": True}

    @app.get("/api/static/{filename}")
    def static(filename: str):
        if filename not in files:
            raise HTTPException(404)
        return Response(files[filename], media_type="application/json")

    @app.get("/api/cctv/cameras")
    def cameras():
        return {"cameras": []}

    @app.get("/api/traffic/corridors")
    def traffic():
        return {"corridors": []}

    @app.websocket("/api/live")
    async def live(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin is not None and origin not in (
            f"http://127.0.0.1:{frontend_port}", f"http://localhost:{frontend_port}"
        ):
            await ws.close(code=1008)
            return
        await serve_live(ws, sim.store, hub, version)

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--at", default="10:30")
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--frontend-port", type=int, default=3011)
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    source = json.loads(raw)
    ids = reviewed_next_day_ids(args.snapshot, args.date, source, raw)
    data, report = build_pilot(source, load_snapshots(str(ROOT / "data" / "static")), args.date, next_day_ids=ids)
    if not data["trips"]:
        parser.error("No valid pilot trips")
    print("Preview:", report["line_counts"], "rejected:", len(report["rejected"]), flush=True)
    start = datetime.fromisoformat(f"{args.date.isoformat()}T{args.at}").replace(tzinfo=WIB)
    uvicorn.run(create_preview_app(data, start, args.frontend_port), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
