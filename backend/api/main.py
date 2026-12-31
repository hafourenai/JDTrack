"""FastAPI application factory."""
import asyncio
import hashlib
import json
import logging
import re
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from backend.api.bmkg import create_bmkg_router
from backend.api.cctv import UpstreamFetcher, create_cctv_router
from backend.api.crowd import create_crowd_router
from backend.api.openkrl import create_openkrl_router
from backend.api.osint import create_osint_router
from backend.api.live import TickHub, feed_summary, fleet_counts, serve_live
from backend.cctv_depok import run_depok_keepalive_loop
from backend.cctv_registry import CctvRegistry, load_active_registry
from backend.config import Settings
from backend.corridors import build_jabodetabek_30_corridors
from backend.logging_security import configure_http_logging
from backend.store import MemoryStore, RedisError, RedisStore, Store

WIB = ZoneInfo("Asia/Jakarta")

STATIC_NAME = re.compile(r"^(core|rest|patterns)-[a-f0-9]{16}\.json$")
IMMUTABLE = "public, max-age=31536000, immutable"


def read_version(root: Path) -> str:
    try:
        return str(json.loads((root / "manifest.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):
        return "unbuilt"


@lru_cache(maxsize=64)
def file_etag(path: str, size: int, mtime_ns: int) -> str:
    return '"' + hashlib.sha256(Path(path).read_bytes()).hexdigest() + '"'


def encoding_preferences(header: str) -> list[str]:
    qualities: dict[str, float] = {}
    for part in header.lower().split(","):
        fields = [p.strip() for p in part.split(";")]
        if not fields[0]:
            continue
        q = 1.0
        for field in fields[1:]:
            if field.startswith("q="):
                try:
                    q = float(field[2:])
                except ValueError:
                    q = 0
        qualities[fields[0]] = q if 0 <= q <= 1 else 0
    return sorted(("br", "gzip", "identity"), key=lambda e: (
        qualities.get(e, qualities.get("*", 1 if e == "identity" else 0)), -("br", "gzip", "identity").index(e)),
        reverse=True)


def quality(header: str, encoding: str) -> float:
    q = {}
    for part in header.lower().split(","):
        fields = [p.strip() for p in part.split(";")]
        try:
            q[fields[0]] = float(next((f[2:] for f in fields[1:] if f.startswith("q=")), "1"))
        except ValueError:
            q[fields[0]] = 0
    return q.get(encoding, (0 if encoding == "identity" and q.get("*") == 0 else
                             1 if encoding == "identity" else q.get("*", 0)))


def _ensure_backend_logging() -> None:
    pkg_log = logging.getLogger("backend")
    if pkg_log.level == logging.NOTSET:
        pkg_log.setLevel(logging.INFO)
    if not pkg_log.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     [%(name)s] %(message)s"))
        pkg_log.addHandler(handler)
        pkg_log.propagate = False
    configure_http_logging()


def create_app(
    store: Store | None = None,
    settings: Settings | None = None,
    cctv_registry: CctvRegistry | None = None,
    cctv_fetcher: UpstreamFetcher | None = None,
    transit_data: dict[str, Any] | None = None,
) -> FastAPI:
    _ensure_backend_logging()
    settings = settings or Settings()
    store = store or RedisStore(settings.redis_url)
    hub = TickHub(settings.max_connections)
    registry = cctv_registry if cctv_registry is not None else load_active_registry(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        depok_task = None
        if isinstance(store, MemoryStore):
            loop = asyncio.get_running_loop()
            store.on_tick = lambda: loop.call_soon_threadsafe(hub.notify)
        else:
            task = asyncio.create_task(hub.listen(settings.redis_url))
        if cctv_fetcher is None and not settings.cctv_mock_mode:
            depok_task = asyncio.create_task(run_depok_keepalive_loop(registry, store=store, settings=settings))
        yield
        if isinstance(store, MemoryStore):
            store.on_tick = None
        for bg in (task, depok_task):
            if bg:
                bg.cancel()
                with suppress(asyncio.CancelledError):
                    await bg

    app = FastAPI(title="Transit simulation", lifespan=lifespan)
    origins = []
    for entry in settings.cors_origins.split(","):
        origin = entry.strip().rstrip("/")
        if origin.startswith("^") or ".*" in origin:
            logging.getLogger(__name__).warning(
                "Ignoring regex-like entry in CORS_ORIGINS. Use CORS_ORIGIN_REGEX for patterns."
            )
        elif origin:
            origins.append(origin)
    origin_regex = settings.cors_origin_regex.strip() or None
    if origins or origin_regex:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_origin_regex=origin_regex,
            allow_credentials="*" not in origins,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["ETag", "X-Cache", "Content-Encoding"],
        )
    app.state.hub = hub
    app.state.store = store
    app.state.static_version = read_version(settings.static_dir)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # Share the expensive fleet scan across tabs in this worker only.
    counts_lock = Lock()
    cached_counts: dict | None = None
    counts_expire_at = 0.0

    @app.get("/api/meta")
    def meta() -> dict:
        nonlocal cached_counts, counts_expire_at
        try:
            with counts_lock:
                now = monotonic()
                if cached_counts is None or now >= counts_expire_at:
                    cached_counts = fleet_counts(store, trusted_only=settings.require_trusted_schedules)
                    counts_expire_at = now + 3.0
                counts = cached_counts
            feed = feed_summary(store, counts)
            sim_ts = store.sim_time()
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc
        return {**feed, "static_version": app.state.static_version,
                "server_time": sim_ts or datetime.now(timezone.utc).isoformat()}

    @app.get("/api/static/{filename}")
    def static_file(filename: str, request: Request) -> Response:
        if not STATIC_NAME.fullmatch(filename):
            raise HTTPException(404)
        root = settings.static_dir.resolve()
        if filename.startswith('rest-') and settings.require_trusted_schedules:
            try:
                manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                raise HTTPException(404)
            if manifest.get('schedule_audit') != 'trusted_only' or manifest.get('files', {}).get('rest') != filename:
                raise HTTPException(404)
        original = (root / filename).resolve()
        if original.parent != root or not original.is_file():
            raise HTTPException(404)
        accept = request.headers.get("accept-encoding", "")
        candidates = encoding_preferences(accept)
        path, encoding = original, "identity"
        for enc in candidates:
            candidate = Path(str(original) + {"br": ".br", "gzip": ".gz", "identity": ""}[enc])
            if quality(accept, enc) > 0 and candidate.is_file():
                path, encoding = candidate, enc
                break
        else:
            raise HTTPException(406)
        stat = path.stat()
        tag = file_etag(str(path), stat.st_size, stat.st_mtime_ns)
        headers = {"ETag": tag, "Cache-Control": IMMUTABLE, "Vary": "Accept-Encoding"}
        if encoding != "identity":
            headers["Content-Encoding"] = encoding
        if any(t.strip().removeprefix("W/") in (tag, "*") for t in request.headers.get("if-none-match", "").split(",")):
            return Response(status_code=304, headers=headers)
        return FileResponse(path, media_type="application/json", headers=headers)

    corridors_base = (
        transit_data.get("corridors") if transit_data and transit_data.get("corridors") else build_jabodetabek_30_corridors()
    )

    @app.get("/api/traffic/corridors")
    def traffic_corridors() -> dict[str, Any]:
        try:
            live_map = store.traffic()
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc

        now_wib = datetime.now(WIB)
        hour = now_wib.hour
        items: list[dict[str, Any]] = []
        latest_ts: str | None = None
        for c in corridors_base:
            cid = c["corridor_id"]
            free_flow = float(c.get("freeflow_speed_mps") or 14.0)
            typical = float(c["typical_speed_mps"][hour])
            entry = live_map.get(cid) or {}
            speed = float(entry.get("speed_mps", typical))
            ratio = float(
                entry.get(
                    "congestion_ratio",
                    round(min(1.0, max(0.0, speed / max(free_flow, 0.01))), 3),
                )
            )
            source = entry.get("source") or ("tomtom" if entry.get("has_live_traffic") else "historical_mock")
            updated_at = entry.get("updated_at") or now_wib.isoformat()
            if entry.get("updated_at") and (latest_ts is None or entry["updated_at"] > latest_ts):
                latest_ts = entry["updated_at"]
            items.append(
                {
                    "corridor_id": cid,
                    "name": c["name"],
                    "zone": c["zone"],
                    "coords": [list(pt) for pt in c.get("coords", [])],
                    "speed_mps": round(speed, 2),
                    "free_flow_mps": round(free_flow, 2),
                    "congestion_ratio": round(ratio, 3),
                    "source": source,
                    "updated_at": updated_at,
                }
            )
        return {"updated_at": latest_ts or now_wib.isoformat(), "corridors": items}

    @app.websocket("/api/live")
    async def live(ws: WebSocket) -> None:
        await serve_live(ws, store, hub, app.state.static_version, trusted_only=settings.require_trusted_schedules)

    app.state.cctv_registry = registry
    app.include_router(create_osint_router())
    app.include_router(create_bmkg_router())
    app.include_router(create_openkrl_router(settings.static_dir, allow_archived=not settings.require_trusted_schedules))
    app.include_router(
        create_cctv_router(
            store, registry, mock_mode=settings.cctv_mock_mode, fetcher=cctv_fetcher, settings=settings
        )
    )
    app.include_router(
        create_crowd_router(store, settings.static_dir, transit_data=transit_data)
    )

    return app


app = create_app()
