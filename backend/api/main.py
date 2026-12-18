"""FastAPI application factory."""
import asyncio
import hashlib
import json
import re
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response

from backend.api.live import TickHub, feed_summary, serve_live
from backend.config import Settings
from backend.store import MemoryStore, RedisError, RedisStore, Store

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


def create_app(store: Store | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = store or RedisStore(settings.redis_url)
    hub = TickHub(settings.max_connections)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if isinstance(store, MemoryStore):
            loop = asyncio.get_running_loop()
            store.on_tick = lambda: loop.call_soon_threadsafe(hub.notify)
        else:
            task = asyncio.create_task(hub.listen(settings.redis_url))
        yield
        if isinstance(store, MemoryStore):
            store.on_tick = None
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Transit simulation", lifespan=lifespan)
    app.state.hub = hub
    app.state.store = store
    app.state.static_version = read_version(settings.static_dir)

    @app.get("/api/meta")
    def meta() -> dict:
        try:
            feed = feed_summary(store)
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc
        return {**feed, "static_version": app.state.static_version,
                "server_time": datetime.now(timezone.utc).isoformat()}

    @app.get("/api/static/{filename}")
    def static_file(filename: str, request: Request) -> Response:
        if not STATIC_NAME.fullmatch(filename):
            raise HTTPException(404)
        root = settings.static_dir.resolve()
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

    @app.websocket("/api/live")
    async def live(ws: WebSocket) -> None:
        await serve_live(ws, store, hub, app.state.static_version)

    return app


app = create_app()
