"""Session cookie, status polling, and featured-camera heartbeat for Dishub Depok."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.cctv_registry import CctvCameraSpec, CctvRegistry, is_camera_curated
from backend.config import Settings
from backend.store import Store

log = logging.getLogger(__name__)
DEPOK_BASE_URL = "https://dishub.depok.go.id"
DEPOK_REFERER = f"{DEPOK_BASE_URL}/cctv"
HEARTBEAT_INTERVAL_SEC = 20.0
_last_heartbeat_at: dict[str, float] = {}
_auth_backoff_until = 0.0
_auth_backoff_sec = 60.0
_session_signature: tuple[int, int] | None = None
_missing_session_warned = False
_last_standby_ids: frozenset[str] | None = None


def _session_dir(override: Path | None = None) -> Path:
    return override if override is not None else Path(os.getenv("DEPOK_SESSION_DIR", ".tmp"))


def _proxy_options() -> dict[str, str]:
    proxy = os.getenv("DEPOK_PROXY_URL", "").strip()
    return {"proxy": proxy} if proxy else {}


def _session_state(base: Path) -> bool:
    global _session_signature, _auth_backoff_until, _auth_backoff_sec
    try:
        signature = ((base / "depok_session.json").stat().st_mtime_ns,
                     (base / "depok_cookies.json").stat().st_mtime_ns)
    except OSError:
        return False
    if signature != _session_signature:
        _session_signature = signature
        _auth_backoff_until = 0.0
        _auth_backoff_sec = 60.0
    return True


def _auth_backoff_active(base: Path) -> bool:
    _session_state(base)
    return time.monotonic() < _auth_backoff_until


def _mark_auth_expired() -> None:
    global _auth_backoff_until, _auth_backoff_sec
    _auth_backoff_until = time.monotonic() + _auth_backoff_sec
    _auth_backoff_sec = min(300.0, _auth_backoff_sec * 2)


def is_depok_camera(cam: CctvCameraSpec) -> bool:
    return cam.provider_id == "atcs_depok" or urlsplit(cam.upstream_stream_url or "").netloc.lower() == "dishub.depok.go.id"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


def get_depok_upstream_headers(session_dir: Path | None = None) -> dict[str, str]:
    base = _session_dir(session_dir)
    headers: dict[str, str] = {}
    cookies = _read_json(base / "depok_cookies.json")
    if isinstance(cookies, list):
        pairs = [f"{c['name']}={c['value']}" for c in cookies if isinstance(c, dict) and c.get("name") and c.get("value") is not None]
        if pairs:
            headers["Cookie"] = "; ".join(pairs)
    session = _read_json(base / "depok_session.json")
    if isinstance(session, dict) and session.get("user_agent"):
        headers["User-Agent"] = str(session["user_agent"])
    return headers


def _camera_num(cam: CctvCameraSpec) -> str:
    if cam.camera_id.startswith("cam-depok-"):
        return cam.camera_id[len("cam-depok-"):]
    return Path(urlsplit(cam.upstream_stream_url or "").path).stem


def _load_cookies_jar(path: Path) -> httpx.Cookies:
    jar = httpx.Cookies()
    cookies = _read_json(path)
    if isinstance(cookies, list):
        for c in cookies:
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None:
                jar.set(str(c["name"]), str(c["value"]), domain=str(c.get("domain") or "dishub.depok.go.id"), path=str(c.get("path") or "/"))
    return jar


def _persist_cookies_if_updated(resp: httpx.Response, client: httpx.AsyncClient, path: Path) -> None:
    if not resp.headers.get("set-cookie"):
        return
    cookies = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path} for c in client.cookies.jar]
    try:
        path.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("Unable to persist Depok cookies: %s", exc)


async def maybe_send_depok_heartbeat(cam: CctvCameraSpec, session_dir: Path | None = None) -> None:
    if not is_depok_camera(cam):
        return
    base = _session_dir(session_dir)
    if not _session_state(base) or _auth_backoff_active(base):
        return
    session = _read_json(base / "depok_session.json")
    if not isinstance(session, dict) or not session.get("_token") or not session.get("client_token"):
        return
    ip = (session.get("ip_map") or {}).get(_camera_num(cam)) if isinstance(session.get("ip_map"), dict) else None
    ip = ip or session.get("ip")
    if not ip:
        return
    ip = str(ip)
    now = time.monotonic()
    if now - _last_heartbeat_at.get(str(ip), 0.0) < HEARTBEAT_INTERVAL_SEC:
        return
    _last_heartbeat_at[str(ip)] = now
    headers = {"User-Agent": str(session.get("user_agent") or "Mozilla/5.0"), "Referer": DEPOK_REFERER, "Origin": DEPOK_BASE_URL}
    async with httpx.AsyncClient(cookies=_load_cookies_jar(base / "depok_cookies.json"), headers=headers, timeout=5, **_proxy_options()) as client:
        resp = await client.post(f"{DEPOK_BASE_URL}/cctv/heartbeat", data={"ip": ip, "client_token": session["client_token"], "_token": session["_token"]})
        if resp.status_code in (401, 403, 419):
            _mark_auth_expired()
            log.warning("Depok heartbeat auth expired (HTTP %s); backing off", resp.status_code)
        else:
            _persist_cookies_if_updated(resp, client, base / "depok_cookies.json")


async def run_depok_keepalive_loop(
    registry: CctvRegistry,
    session_dir: Path | None = None,
    *,
    store: Store | None = None,
    settings: Settings | None = None,
    interval_sec: float = HEARTBEAT_INTERVAL_SEC,
    status_poll_sec: float = 45.0,
) -> None:
    global _missing_session_warned, _last_standby_ids
    depok_cameras = {cam.camera_id: cam for cam in registry.cameras.values() if is_depok_camera(cam)}
    if not depok_cameras:
        return
    settings = settings or Settings()
    base = _session_dir(session_dir)
    last_status_poll = 0.0
    ip_map: dict[str, str] = {}
    live_ips: set[str] = set()
    while True:
        try:
            if not _session_state(base):
                if not _missing_session_warned:
                    log.info("Depok session files missing; keep-alive waits for upload")
                    _missing_session_warned = True
                await asyncio.sleep(interval_sec)
                continue
            _missing_session_warned = False
            session = _read_json(base / "depok_session.json")
            if not isinstance(session, dict) or not session.get("_token"):
                await asyncio.sleep(interval_sec)
                continue
            if _auth_backoff_active(base):
                await asyncio.sleep(min(interval_sec, max(1, _auth_backoff_until - time.monotonic())))
                continue
            async with httpx.AsyncClient(cookies=_load_cookies_jar(base / "depok_cookies.json"), headers={"User-Agent": str(session.get("user_agent") or "Mozilla/5.0"), "Referer": DEPOK_REFERER}, timeout=8, **_proxy_options()) as client:
                now = time.monotonic()
                if now - last_status_poll >= status_poll_sec:
                    response = await client.get(f"{DEPOK_BASE_URL}/cctv/statuses?_={int(time.time() * 1000)}", headers={"X-Requested-With": "XMLHttpRequest"})
                    if response.status_code in (401, 403, 419):
                        _mark_auth_expired()
                        continue
                    response.raise_for_status()
                    last_status_poll = now
                    records = response.json().get("cameras") or []
                    ip_map = {number: str(c["ip"]).strip() for c in records if c.get("ip") for number in (str(c["ip"]).replace(".", ""),)}
                    by_num = {str(c.get("ip", "")).replace(".", ""): c for c in records if c.get("ip")}
                    standby: set[str] = set()
                    live_ips.clear()
                    for cid, cam in depok_cameras.items():
                        if not is_camera_curated(cam, settings):
                            continue
                        number = _camera_num(cam)
                        record = by_num.get(number, {})
                        exists = int(record.get("exists", 0) or 0) == 1
                        status_on = int(record.get("status_on", 0) or 0) == 1
                        if status_on and exists:
                            state, status = "live", "online"
                            if record.get("ip"):
                                live_ips.add(str(record["ip"]).strip())
                        elif status_on:
                            state, status = "standby", "standby"
                            standby.add(cid)
                        else:
                            state, status = "offline", "offline"
                        if store is not None:
                            await asyncio.to_thread(store.set_cctv_health, cid, {"status": status, "stream_state": state, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
                    frozen = frozenset(standby)
                    if standby and frozen != _last_standby_ids:
                        log.warning("Depok curated cameras in standby: %s", ", ".join(sorted(standby)))
                    _last_standby_ids = frozen
                    session["ip_map"] = ip_map
                    try:
                        (base / "depok_session.json").write_text(json.dumps(session, indent=2), encoding="utf-8")
                    except OSError as exc:
                        log.warning("Unable to persist Depok IP map: %s", exc)
                token = str(session.get("client_token") or f"v_{secrets.token_hex(8)}")
                for ip in sorted(live_ips):
                    if time.monotonic() - _last_heartbeat_at.get(ip, 0.0) < interval_sec - 2:
                        continue
                    _last_heartbeat_at[ip] = time.monotonic()
                    resp = await client.post(f"{DEPOK_BASE_URL}/cctv/heartbeat", data={"ip": ip, "client_token": token, "_token": session["_token"]}, headers={"Origin": DEPOK_BASE_URL, "X-Requested-With": "XMLHttpRequest"})
                    if resp.status_code in (401, 403, 419):
                        _mark_auth_expired()
                        break
                    _persist_cookies_if_updated(resp, client, base / "depok_cookies.json")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("Depok keep-alive cycle failed: %s", exc)
        await asyncio.sleep(interval_sec)
