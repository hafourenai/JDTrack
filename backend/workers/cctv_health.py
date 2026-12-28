"""Periodic CCTV health check worker with circuit breaker and mock mode."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from backend.logging_security import configure_http_logging

from backend.cctv_depok import get_depok_upstream_headers, is_depok_camera
from backend.cctv_registry import is_camera_curated
from backend.cctv_registry import CctvCameraSpec, load_active_registry
from backend.cctv_security import validate_upstream_url
from backend.config import Settings
from backend.store import RedisError, RedisStore, Store

WIB = ZoneInfo("Asia/Jakarta")
FAILURE_THRESHOLD = 3
MAX_BACKOFF_SEC = 1800  # 30 minutes
PROBE_TIMEOUT_SEC = 3.0
DEGRADED_LATENCY_MS = 2000.0

log = logging.getLogger(__name__)

ProbeFn = Callable[[CctvCameraSpec], Awaitable[float]]


async def mock_probe(cam: CctvCameraSpec) -> float:
    """Offline deterministic health probe for local dev and tests."""
    _ = cam
    return 12.0


async def default_http_probe(cam: CctvCameraSpec) -> float:
    """Probe an upstream camera URL with a short 3s timeout and anti-SSRF validation."""
    target = (
        cam.upstream_snapshot_url
        if cam.stream_type == "snapshot"
        else (cam.upstream_stream_url or cam.upstream_snapshot_url)
    )
    if not target:
        raise ValueError(f"Camera {cam.camera_id} has no upstream URL configured")

    validate_upstream_url(target, resolve_dns=True)
    headers = {"User-Agent": "JDTrack-CCTV-Health/1.0"}
    if cam.referer_header:
        headers["Referer"] = cam.referer_header
    proxy = None
    if is_depok_camera(cam):
        depok_headers = get_depok_upstream_headers()
        if not depok_headers:
            raise RuntimeError("Depok session/cookies missing")
        headers.update(depok_headers)
        proxy = os.getenv("DEPOK_PROXY_URL", "").strip() or None

    start = time.monotonic()
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_SEC, follow_redirects=False, proxy=proxy) as client:
        async with client.stream("GET", target, headers=headers) as resp:
            latency_ms = (time.monotonic() - start) * 1000.0
            if resp.status_code >= 400 or 300 <= resp.status_code < 400:
                raise RuntimeError(f"Unexpected upstream HTTP {resp.status_code}")
            return latency_ms


def _parse_iso(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=WIB)
    return dt


async def check_once(
    store: Store,
    cameras: Iterable[CctvCameraSpec],
    probe: ProbeFn | None = None,
    *,
    now: datetime | None = None,
    interval_sec: int = 180,
    mock_mode: bool = False,
) -> dict[str, dict]:
    """Run one health-check cycle honoring per-camera circuit-breaker backoff windows."""
    checked_at = (now or datetime.now(WIB)).astimezone(WIB)
    active_probe: ProbeFn = probe if probe is not None else (mock_probe if mock_mode else default_http_probe)
    existing_map = await asyncio.to_thread(store.cctv_health)
    settings = Settings()
    results: dict[str, dict] = {}
    depok_missing_warned = False

    for cam in cameras:
        if not cam.enabled or not is_camera_curated(cam, settings):
            continue

        prev = existing_map.get(cam.camera_id, {})
        if is_depok_camera(cam):
            if prev.get("stream_state") in {"standby", "starting", "offline"} or prev.get("status") == "standby":
                results[cam.camera_id] = dict(prev)
                continue
            if probe is None and not mock_mode and not prev:
                continue
        prev_failures = int(prev.get("consecutive_failures", 0) or 0)
        next_check_at = _parse_iso(prev.get("next_check_at"))

        # Circuit breaker open: skip probing until backoff window expires
        if prev_failures >= FAILURE_THRESHOLD and next_check_at is not None and checked_at < next_check_at:
            results[cam.camera_id] = dict(prev)
            continue

        try:
            latency_ms = await active_probe(cam)
            status = "degraded" if latency_ms > DEGRADED_LATENCY_MS else "online"
            record = {
                "status": status,
                "latency_ms": round(latency_ms, 1),
                "consecutive_failures": 0,
                "checked_at": checked_at.isoformat(),
                "next_check_at": (checked_at + timedelta(seconds=interval_sec)).isoformat(),
            }
            if is_depok_camera(cam) and prev.get("stream_state") == "live":
                record["stream_state"] = "live"
        except Exception as exc:
            if is_depok_camera(cam) and "session/cookies missing" in str(exc):
                if not depok_missing_warned:
                    log.warning("Depok CCTV health probes skipped: session/cookies missing")
                    depok_missing_warned = True
                continue
            if is_depok_camera(cam) and "HTTP 404" in str(exc):
                record = {
                    "status": "standby",
                    "stream_state": "standby",
                    "latency_ms": None,
                    "consecutive_failures": 0,
                    "checked_at": checked_at.isoformat(),
                    "next_check_at": (checked_at + timedelta(seconds=interval_sec)).isoformat(),
                }
                await asyncio.to_thread(store.set_cctv_health, cam.camera_id, record)
                results[cam.camera_id] = record
                continue
            failures = prev_failures + 1
            if failures < FAILURE_THRESHOLD:
                status = "degraded"
                next_at = checked_at + timedelta(seconds=interval_sec)
            else:
                status = "offline"
                backoff = min(MAX_BACKOFF_SEC, interval_sec * (2 ** (failures - FAILURE_THRESHOLD + 1)))
                next_at = checked_at + timedelta(seconds=backoff)
            log.warning(
                "CCTV health check failed for %s (failure=%d, status=%s): %s",
                cam.camera_id,
                failures,
                status,
                exc,
            )
            record = {
                "status": status,
                "latency_ms": None,
                "consecutive_failures": failures,
                "checked_at": checked_at.isoformat(),
                "next_check_at": next_at.isoformat(),
            }

        await asyncio.to_thread(store.set_cctv_health, cam.camera_id, record)
        results[cam.camera_id] = record

    return results


async def run_worker() -> None:
    settings = Settings()
    registry = load_active_registry(settings)
    store = RedisStore(settings.redis_url)
    interval = max(15, settings.cctv_health_interval_sec)
    log.info(
        "Starting CCTV health worker (%d cameras, interval=%ds, mock=%s)",
        len(registry.cameras),
        interval,
        settings.cctv_mock_mode,
    )
    while True:
        try:
            await check_once(
                store,
                registry.cameras.values(),
                interval_sec=interval,
                mock_mode=settings.cctv_mock_mode,
            )
        except RedisError as exc:
            log.warning("CCTV health state store unavailable: %s", exc)
        await asyncio.sleep(interval)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    configure_http_logging()
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
