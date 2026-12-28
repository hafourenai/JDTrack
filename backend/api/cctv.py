"""FastAPI router for public CCTV catalog, cached snapshot proxy, and HLS proxy."""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import math
import os
import posixpath
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit
from weakref import WeakValueDictionary
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from backend.cctv_depok import (
    get_depok_upstream_headers,
    is_depok_auto_start_enabled,
    is_depok_camera,
    maybe_send_depok_heartbeat,
    request_depok_camera_wake,
    touch_depok_viewer_lease,
)
from backend.cctv_registry import CctvCameraSpec, CctvRegistry, is_camera_curated
from backend.config import Settings
from backend.cctv_security import SsrfBlockedError, validate_upstream_url
from backend.store import RedisError, Store

WIB = ZoneInfo("Asia/Jakarta")
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_MANIFEST_BYTES = 512 * 1024       # 512 KB
MAX_SEGMENT_BYTES = 4 * 1024 * 1024   # 4 MB
SNAPSHOT_TIMEOUT_SEC = 5.0
MANIFEST_TIMEOUT_SEC = 5.0
SEGMENT_TIMEOUT_SEC = 8.0
MANIFEST_CACHE_TTL_SEC = 2
VALID_STATUSES = {"online", "standby", "degraded", "offline"}
ALLOWED_SEGMENT_EXTS = {".ts", ".m4s", ".mp4", ".aac", ".m3u8", ".vtt", ".key"}
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

URI_ATTR_RE = re.compile(r'URI="([^"]+)"')

UpstreamFetcher = Callable[[str, dict[str, str], int, float], Awaitable[tuple[bytes, str]]]


class UpstreamFetchError(RuntimeError):
    """Raised when an upstream CCTV fetch fails or returns an error status."""


class PayloadTooLargeError(UpstreamFetchError):
    """Raised when an upstream CCTV response exceeds the allowed byte cap."""


async def httpx_upstream_fetcher(
    url: str, headers: dict[str, str], max_bytes: int, timeout_sec: float,
    *, proxy: str | None = None,
) -> tuple[bytes, str]:
    """Fetch an upstream resource with SSRF validation, no redirects, and strict byte cap."""
    validate_upstream_url(url, resolve_dns=True)
    try:
        async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=False, proxy=proxy) as client:
            async with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code >= 400 or 300 <= resp.status_code < 400:
                    raise UpstreamFetchError(f"Upstream HTTP {resp.status_code}")
                content_length = resp.headers.get("content-length")
                if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                    raise PayloadTooLargeError("Upstream Content-Length exceeds limit")
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise PayloadTooLargeError("Upstream response exceeded size limit")
                    chunks.append(chunk)
                content_type = resp.headers.get("content-type", "application/octet-stream").split(";")[0].strip()
                return b"".join(chunks), content_type or "application/octet-stream"
    except (SsrfBlockedError, UpstreamFetchError):
        raise
    except httpx.HTTPError as exc:
        raise UpstreamFetchError(f"Upstream request failed: {exc}") from exc


def render_mock_snapshot_svg(
    cam: CctvCameraSpec, operator_name: str, now: datetime | None = None
) -> bytes:
    """Render a lightweight offline SVG placeholder frame for mock dev and visual checks."""
    ts = (now or datetime.now(WIB)).astimezone(WIB).strftime("%H:%M:%S WIB")
    name = html.escape(cam.name)
    corridor = html.escape(cam.corridor)
    operator = html.escape(operator_name)
    cam_id = html.escape(cam.camera_id)
    coords = f"{cam.lat:.4f}, {cam.lon:.4f}"
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">'
        '<defs>'
        '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#0B101B"/><stop offset="100%" stop-color="#1A2234"/>'
        '</linearGradient>'
        '</defs>'
        '<rect width="640" height="360" fill="url(#bg)"/>'
        '<g stroke="#334155" stroke-width="1" opacity="0.35">'
        '<line x1="0" y1="90" x2="640" y2="90"/><line x1="0" y1="180" x2="640" y2="180"/>'
        '<line x1="0" y1="270" x2="640" y2="270"/><line x1="160" y1="0" x2="160" y2="360"/>'
        '<line x1="320" y1="0" x2="320" y2="360"/><line x1="480" y1="0" x2="480" y2="360"/>'
        '</g>'
        '<rect x="24" y="24" width="136" height="28" rx="14" fill="#003824" stroke="#10B981" stroke-width="1.5"/>'
        '<circle cx="42" cy="38" r="5" fill="#10B981"/>'
        '<text x="54" y="42" fill="#6FFBBE" font-family="monospace" font-size="12" font-weight="bold">MOCK LIVE</text>'
        f'<text x="616" y="42" text-anchor="end" fill="#94A3B8" font-family="monospace" font-size="12">{ts}</text>'
        f'<text x="320" y="168" text-anchor="middle" fill="#F1F5F9" font-family="sans-serif" font-size="22" font-weight="bold">{name}</text>'
        f'<text x="320" y="198" text-anchor="middle" fill="#38BDF8" font-family="sans-serif" font-size="14">{operator} · {corridor}</text>'
        f'<text x="320" y="226" text-anchor="middle" fill="#94A3B8" font-family="monospace" font-size="12">{cam_id} · {coords}</text>'
        '<text x="320" y="328" text-anchor="middle" fill="#64748B" font-family="monospace" font-size="11">'
        'JDTrack Offline Preview · CCTV_MOCK_MODE=1</text>'
        '</svg>'
    )
    return svg.encode("utf-8")


def _base_dir_url(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path or "/"
    dir_path = path.rsplit("/", 1)[0] + "/"
    return f"{parts.scheme}://{parts.netloc}{dir_path}"


def _normalize_relative_path_and_query(raw_path: str) -> tuple[str, str]:
    if not raw_path or "://" in raw_path or "\\" in raw_path or "\x00" in raw_path:
        raise ValueError("Invalid segment path")
    no_frag = raw_path.split("#", 1)[0]
    path_part, _, query_part = no_frag.partition("?")
    if path_part.startswith("/"):
        raise ValueError("Absolute segment path is not allowed")
    norm = posixpath.normpath(path_part)
    if norm in ("", ".") or norm.startswith("/") or norm.startswith("..") or "/../" in f"/{norm}/":
        raise ValueError("Path traversal is not allowed")
    ext = posixpath.splitext(norm)[1].lower()
    if ext not in ALLOWED_SEGMENT_EXTS:
        raise ValueError(f"Disallowed segment extension: {ext!r}")
    return norm, query_part


def _to_proxy_hls_url(
    camera_id: str, target_ref: str, manifest_base_dir: str, root_base_dir: str
) -> str:
    if "://" in target_ref:
        resolved = target_ref
    else:
        resolved = urljoin(manifest_base_dir, target_ref)
    if not resolved.startswith(root_base_dir):
        raise UpstreamFetchError("HLS manifest references URI outside camera base prefix")
    rel = resolved[len(root_base_dir):]
    try:
        norm, query_part = _normalize_relative_path_and_query(rel)
    except ValueError as exc:
        raise UpstreamFetchError(str(exc)) from exc
    full_rel = f"{norm}?{query_part}" if query_part else norm
    endpoint = "playlist" if norm.lower().endswith(".m3u8") else "segment"
    return f"/api/cctv/cameras/{camera_id}/hls/{endpoint}?path={quote(full_rel, safe='')}"


def rewrite_hls_manifest(
    manifest_text: str,
    upstream_manifest_url: str,
    camera_id: str,
    root_stream_url: str | None = None,
) -> str:
    """Rewrite relative (and same-prefix) HLS URIs to go through our confined playlist/segment proxy."""
    manifest_base_dir = _base_dir_url(upstream_manifest_url)
    root_base_dir = _base_dir_url(root_stream_url or upstream_manifest_url)
    out_lines: list[str] = []
    for raw_line in manifest_text.splitlines():
        line = raw_line.strip()
        if not line:
            out_lines.append("")
            continue
        if line.startswith("#"):
            def replace_uri(match: re.Match[str]) -> str:
                proxied = _to_proxy_hls_url(
                    camera_id, match.group(1), manifest_base_dir, root_base_dir
                )
                return f'URI="{proxied}"'

            out_lines.append(URI_ATTR_RE.sub(replace_uri, raw_line))
        else:
            out_lines.append(
                _to_proxy_hls_url(camera_id, line, manifest_base_dir, root_base_dir)
            )
    return "\n".join(out_lines) + "\n"


def _parse_bbox(raw: str) -> tuple[float, float, float, float]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise HTTPException(400, "bbox must be minLon,minLat,maxLon,maxLat")
    try:
        w, s, e, n = (float(x) for x in parts)
    except ValueError as exc:
        raise HTTPException(400, "bbox coordinates must be numeric") from exc
    if not all(math.isfinite(x) for x in (w, s, e, n)) or w > e or s > n:
        raise HTTPException(400, "Invalid bbox bounds")
    return w, s, e, n


def _resolve_camera_urls(cam: CctvCameraSpec, *, mock_mode: bool) -> tuple[str, str | None]:
    if cam.delivery_mode == "direct":
        stream_url = cam.upstream_stream_url or cam.upstream_snapshot_url or ""
        return stream_url, cam.upstream_snapshot_url
    if cam.delivery_mode == "proxy_snapshot":
        snap_url = f"/api/cctv/cameras/{cam.camera_id}/snapshot"
        return snap_url, snap_url
    if cam.delivery_mode == "proxy_hls":
        stream_url = f"/api/cctv/cameras/{cam.camera_id}/hls/index.m3u8"
        snap_url = (
            f"/api/cctv/cameras/{cam.camera_id}/snapshot"
            if (cam.upstream_snapshot_url or mock_mode)
            else None
        )
        return stream_url, snap_url
    # embed
    return cam.upstream_stream_url or "", cam.upstream_snapshot_url


def _upstream_headers(cam: CctvCameraSpec) -> dict[str, str]:
    headers = {"User-Agent": BROWSER_USER_AGENT}
    if cam.referer_header:
        headers["Referer"] = cam.referer_header
    if is_depok_camera(cam):
        headers.update(get_depok_upstream_headers())
    return headers


def create_cctv_router(
    store: Store,
    registry: CctvRegistry,
    *,
    mock_mode: bool = False,
    fetcher: UpstreamFetcher | None = None,
    settings: Settings | None = None,
) -> APIRouter:
    """Create the `/api/cctv` FastAPI router bound to a store and immutable registry."""
    router = APIRouter(prefix="/api/cctv", tags=["cctv"])
    # Keep a lock only while a request holds it or waits for it.
    locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
    fetch_slots = asyncio.Semaphore(8)
    active_fetcher = fetcher or httpx_upstream_fetcher
    enforce_dns = fetcher is None
    app_settings = settings or Settings()

    async def fetch_upstream(
        cam: CctvCameraSpec, url: str, headers: dict[str, str], max_bytes: int, timeout: float
    ) -> tuple[bytes, str]:
        if fetch_slots.locked():
            raise HTTPException(503, "Camera proxy busy", headers={"Retry-After": "3"})
        async with fetch_slots:
            if fetcher is None and is_depok_camera(cam):
                return await httpx_upstream_fetcher(
                    url, headers, max_bytes, timeout,
                    proxy=os.getenv("DEPOK_PROXY_URL", "").strip() or None,
                )
            return await active_fetcher(url, headers, max_bytes, timeout)

    def require_camera(camera_id: str) -> CctvCameraSpec:
        cam = registry.cameras.get(camera_id)
        if cam is None or not cam.enabled:
            raise HTTPException(404, "Camera not found")
        return cam

    @router.get("/cameras")
    async def list_cameras(
        request: Request,
        bbox: str | None = Query(default=None),
        zone: str | None = Query(default=None),
        status: str | None = Query(default=None),
        include_uncurated: bool = Query(default=False),
        all: bool = Query(default=False),
    ) -> Response:
        bounds = _parse_bbox(bbox) if bbox else None
        show_all = include_uncurated or all
        status_filter = status.lower().strip() if status else None
        if status_filter and status_filter not in VALID_STATUSES:
            raise HTTPException(400, "status must be one of online, standby, degraded, offline")
        zone_filter = zone.lower().strip() if zone else None

        try:
            health_map = await asyncio.to_thread(store.cctv_health)
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc

        items: list[dict] = []
        for cam in registry.cameras.values():
            if not cam.enabled:
                continue
            if not show_all and not is_camera_curated(cam, app_settings):
                continue
            if bounds is not None:
                w, s, e, n = bounds
                if not (w <= cam.lon <= e and s <= cam.lat <= n):
                    continue
            if zone_filter and cam.zone.lower() != zone_filter:
                continue
            health = health_map.get(cam.camera_id, {})
            cam_status = str(health.get("status", "online"))
            if cam_status not in VALID_STATUSES:
                cam_status = "online"
            stream_state = str(health.get("stream_state", "live" if cam_status == "online" else "standby" if cam_status == "standby" else "offline"))
            if stream_state not in {"live", "starting", "standby", "offline"}:
                stream_state = "offline"
            if status_filter and cam_status != status_filter:
                continue

            provider = registry.providers.get(cam.provider_id)
            stream_url, snapshot_url = _resolve_camera_urls(cam, mock_mode=mock_mode)
            items.append(
                {
                    "camera_id": cam.camera_id,
                    "name": cam.name,
                    "corridor": cam.corridor,
                    "zone": cam.zone,
                    "operator": provider.name if provider else cam.provider_id,
                    "lat": cam.lat,
                    "lon": cam.lon,
                    "bearing": cam.bearing,
                    "stream_type": cam.stream_type,
                    "stream_url": stream_url,
                    "snapshot_url": snapshot_url,
                    "status": cam_status,
                    "stream_state": stream_state,
                    "featured": cam.featured,
                    "delivery_mode": cam.delivery_mode,
                    "poll_ttl_sec": cam.poll_ttl_sec,
                    "checked_at": health.get("checked_at"),
                }
            )

        payload = json.dumps({"cameras": items}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        etag = '"' + hashlib.sha256(payload).hexdigest() + '"'
        headers = {"ETag": etag, "Cache-Control": "public, max-age=30"}
        if any(
            t.strip().removeprefix("W/") in (etag, "*")
            for t in request.headers.get("if-none-match", "").split(",")
        ):
            return Response(status_code=304, headers=headers)
        return Response(content=payload, media_type="application/json", headers=headers)

    @router.get("/cameras/{camera_id}/snapshot")
    async def camera_snapshot(camera_id: str) -> Response:
        cam = require_camera(camera_id)
        if cam.delivery_mode not in ("proxy_snapshot", "proxy_hls"):
            raise HTTPException(403, "Snapshot proxy is not enabled for this camera")

        try:
            cached = await asyncio.to_thread(store.get_cctv_snapshot, camera_id)
        except RedisError as exc:
            raise HTTPException(503, "State store unavailable") from exc
        if cached is not None:
            body, content_type = cached
            return Response(
                content=body,
                media_type=content_type,
                headers={"Cache-Control": f"public, max-age={cam.poll_ttl_sec}", "X-Cache": "HIT"},
            )

        lock = locks.setdefault(camera_id, asyncio.Lock())
        async with lock:
            # Double-check after acquiring lock so concurrent callers coalesce to 1 upstream fetch
            try:
                cached = await asyncio.to_thread(store.get_cctv_snapshot, camera_id)
            except RedisError as exc:
                raise HTTPException(503, "State store unavailable") from exc
            if cached is not None:
                body, content_type = cached
                return Response(
                    content=body,
                    media_type=content_type,
                    headers={"Cache-Control": f"public, max-age={cam.poll_ttl_sec}", "X-Cache": "HIT"},
                )

            if mock_mode and fetcher is None:
                provider = registry.providers.get(cam.provider_id)
                operator_name = provider.name if provider else cam.provider_id
                body = render_mock_snapshot_svg(cam, operator_name)
                content_type = "image/svg+xml"
            else:
                upstream = cam.upstream_snapshot_url
                if not upstream:
                    raise HTTPException(404, "No snapshot URL configured for camera")
                try:
                    validate_upstream_url(upstream, resolve_dns=enforce_dns)
                    body, content_type = await fetch_upstream(
                        cam, upstream, _upstream_headers(cam), MAX_SNAPSHOT_BYTES, SNAPSHOT_TIMEOUT_SEC
                    )
                except SsrfBlockedError as exc:
                    raise HTTPException(403, "Camera upstream blocked") from exc
                except UpstreamFetchError as exc:
                    raise HTTPException(502, "Camera upstream unavailable") from exc

            try:
                await asyncio.to_thread(
                    store.set_cctv_snapshot, camera_id, body, content_type, cam.poll_ttl_sec
                )
            except RedisError:
                pass

            return Response(
                content=body,
                media_type=content_type,
                headers={"Cache-Control": f"public, max-age={cam.poll_ttl_sec}", "X-Cache": "MISS"},
            )

    async def _serve_hls_manifest(
        cam: CctvCameraSpec, target_url: str, cache_key_suffix: str
    ) -> Response:
        cache_key = f"hls:{cam.camera_id}:{cache_key_suffix}"
        try:
            cached = await asyncio.to_thread(store.get_cctv_snapshot, cache_key)
        except RedisError:
            cached = None
        if cached is not None:
            if is_depok_camera(cam):
                touch_depok_viewer_lease(cam)
            body, _ = cached
            return Response(
                content=body,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": f"public, max-age={MANIFEST_CACHE_TTL_SEC}", "X-Cache": "HIT"},
            )

        lock = locks.setdefault(cache_key, asyncio.Lock())
        async with lock:
            try:
                cached = await asyncio.to_thread(store.get_cctv_snapshot, cache_key)
            except RedisError:
                cached = None
            if cached is not None:
                if is_depok_camera(cam):
                    touch_depok_viewer_lease(cam)
                body, _ = cached
                return Response(
                    content=body,
                    media_type="application/vnd.apple.mpegurl",
                    headers={"Cache-Control": f"public, max-age={MANIFEST_CACHE_TTL_SEC}", "X-Cache": "HIT"},
                )

            health: dict = {}
            if is_depok_camera(cam) and is_depok_auto_start_enabled() and cache_key_suffix == "index":
                try:
                    health = (await asyncio.to_thread(store.cctv_health)).get(cam.camera_id, {})
                except RedisError:
                    health = {}
                if health.get("stream_state") == "offline" or health.get("status") == "offline":
                    raise HTTPException(
                        503,
                        detail={
                            "message": "Camera is offline (status_on=0)",
                            "stream_state": "offline",
                        },
                    )
                if health.get("stream_state") == "standby":
                    try:
                        validate_upstream_url(target_url, resolve_dns=enforce_dns)
                    except SsrfBlockedError as exc:
                        raise HTTPException(403, "Camera upstream blocked") from exc
                    wake_state = await request_depok_camera_wake(cam, store=store)
                    if wake_state == "starting":
                        raise HTTPException(
                            503,
                            detail={
                                "message": "Camera stream is starting",
                                "stream_state": "starting",
                                "retry_after_sec": 3,
                            },
                            headers={"Retry-After": "3"},
                        )
                    if wake_state == "offline":
                        raise HTTPException(
                            503,
                            detail={
                                "message": "Camera is offline (status_on=0)",
                                "stream_state": "offline",
                            },
                        )
                    if wake_state == "unavailable":
                        raise HTTPException(
                            503,
                            detail={
                                "message": "Camera stream is currently standby (exists=0)",
                                "stream_state": "standby",
                            },
                        )

            try:
                validate_upstream_url(target_url, resolve_dns=enforce_dns)
                if enforce_dns:
                    await maybe_send_depok_heartbeat(cam)
                body, _ = await fetch_upstream(
                    cam, target_url, _upstream_headers(cam), MAX_MANIFEST_BYTES, MANIFEST_TIMEOUT_SEC
                )
                rewritten = rewrite_hls_manifest(
                    body.decode("utf-8"),
                    target_url,
                    cam.camera_id,
                    root_stream_url=cam.upstream_stream_url,
                ).encode("utf-8")
            except SsrfBlockedError as exc:
                raise HTTPException(403, "Camera upstream blocked") from exc
            except (UpstreamFetchError, UnicodeDecodeError) as exc:
                try:
                    health = (await asyncio.to_thread(store.cctv_health)).get(cam.camera_id, {})
                except RedisError:
                    health = {}
                if (
                    is_depok_camera(cam)
                    and is_depok_auto_start_enabled()
                    and health.get("stream_state") != "offline"
                    and health.get("status") != "offline"
                ):
                    wake_state = await request_depok_camera_wake(cam, store=store)
                    if wake_state in {"starting", "ready"}:
                        raise HTTPException(
                            503,
                            detail={
                                "message": "Camera stream is starting",
                                "stream_state": "starting",
                                "retry_after_sec": 3,
                            },
                            headers={"Retry-After": "3"},
                        ) from exc
                    if wake_state == "offline":
                        raise HTTPException(
                            503,
                            detail={
                                "message": "Camera is offline (status_on=0)",
                                "stream_state": "offline",
                            },
                        ) from exc
                if health.get("stream_state") == "starting":
                    raise HTTPException(
                        503,
                        detail={
                            "message": "Camera stream is starting",
                            "stream_state": "starting",
                            "retry_after_sec": 3,
                        },
                        headers={"Retry-After": "3"},
                    ) from exc
                if health.get("stream_state") == "standby" or health.get("status") == "standby":
                    raise HTTPException(
                        503,
                        detail={
                            "message": "Camera stream is currently standby (exists=0)",
                            "stream_state": "standby",
                        },
                    ) from exc
                raise HTTPException(502, "Camera upstream unavailable") from exc

            if is_depok_camera(cam):
                touch_depok_viewer_lease(cam)
                if health.get("stream_state") in {"starting", "standby"}:
                    try:
                        await asyncio.to_thread(
                            store.set_cctv_health,
                            cam.camera_id,
                            {
                                "status": "online",
                                "stream_state": "live",
                                "checked_at": datetime.now(WIB).isoformat(),
                            },
                        )
                    except RedisError:
                        pass

            try:
                await asyncio.to_thread(
                    store.set_cctv_snapshot,
                    cache_key,
                    rewritten,
                    "application/vnd.apple.mpegurl",
                    MANIFEST_CACHE_TTL_SEC,
                )
            except RedisError:
                pass

            return Response(
                content=rewritten,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": f"public, max-age={MANIFEST_CACHE_TTL_SEC}", "X-Cache": "MISS"},
            )

    @router.get("/cameras/{camera_id}/hls/index.m3u8")
    async def camera_hls_manifest(camera_id: str) -> Response:
        cam = require_camera(camera_id)
        if cam.delivery_mode != "proxy_hls":
            raise HTTPException(403, "HLS proxy is not enabled for this camera")

        if mock_mode and fetcher is None:
            mock_manifest = (
                "#EXTM3U\n"
                "#EXT-X-VERSION:3\n"
                "#EXT-X-TARGETDURATION:6\n"
                "#EXT-X-MEDIA-SEQUENCE:0\n"
                "#EXTINF:6.0,\n"
                f"/api/cctv/cameras/{camera_id}/hls/segment?path=mock0.ts\n"
                "#EXT-X-ENDLIST\n"
            )
            return Response(
                content=mock_manifest,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-store"},
            )

        upstream = cam.upstream_stream_url
        if not upstream:
            raise HTTPException(404, "No HLS stream URL configured for camera")
        return await _serve_hls_manifest(cam, upstream, "index")

    @router.get("/cameras/{camera_id}/hls/playlist")
    async def camera_hls_playlist(camera_id: str, path: str = Query(...)) -> Response:
        cam = require_camera(camera_id)
        if cam.delivery_mode != "proxy_hls":
            raise HTTPException(403, "HLS proxy is not enabled for this camera")
        try:
            norm_path, query_part = _normalize_relative_path_and_query(path)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not norm_path.lower().endswith(".m3u8"):
            raise HTTPException(400, "Playlist path must end with .m3u8")
        if mock_mode and fetcher is None:
            raise HTTPException(503, "HLS playlist playback unavailable in mock mode")
        upstream = cam.upstream_stream_url
        if not upstream:
            raise HTTPException(404, "No HLS stream URL configured for camera")

        base_dir = _base_dir_url(upstream)
        rel_with_q = f"{norm_path}?{query_part}" if query_part else norm_path
        target_url = urljoin(base_dir, rel_with_q)
        if not target_url.startswith(base_dir):
            raise HTTPException(403, "Playlist path escapes camera origin/prefix")
        return await _serve_hls_manifest(cam, target_url, rel_with_q)

    @router.get("/cameras/{camera_id}/hls/segment")
    async def camera_hls_segment(camera_id: str, path: str = Query(...)) -> Response:
        cam = require_camera(camera_id)
        if cam.delivery_mode != "proxy_hls":
            raise HTTPException(403, "HLS proxy is not enabled for this camera")

        try:
            norm_path, query_part = _normalize_relative_path_and_query(path)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if mock_mode and fetcher is None:
            raise HTTPException(503, "HLS segment playback unavailable in mock mode")

        upstream = cam.upstream_stream_url
        if not upstream:
            raise HTTPException(404, "No HLS stream URL configured for camera")

        base_dir = _base_dir_url(upstream)
        rel_with_q = f"{norm_path}?{query_part}" if query_part else norm_path
        target_url = urljoin(base_dir, rel_with_q)
        if not target_url.startswith(base_dir):
            raise HTTPException(403, "Segment path escapes camera origin/prefix")

        if norm_path.lower().endswith(".m3u8"):
            return await _serve_hls_manifest(cam, target_url, rel_with_q)

        try:
            validate_upstream_url(target_url, resolve_dns=enforce_dns)
            body, content_type = await fetch_upstream(
                cam, target_url, _upstream_headers(cam), MAX_SEGMENT_BYTES, SEGMENT_TIMEOUT_SEC
            )
        except SsrfBlockedError as exc:
            raise HTTPException(403, "Camera upstream blocked") from exc
        except UpstreamFetchError as exc:
            raise HTTPException(502, "Camera upstream unavailable") from exc

        if is_depok_camera(cam):
            touch_depok_viewer_lease(cam)

        return Response(
            content=body,
            media_type=content_type or "video/mp2t",
            headers={"Cache-Control": "public, max-age=10"},
        )

    return router
