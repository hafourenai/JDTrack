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
HEARTBEAT_GRACE_POLLS = 3
_last_heartbeat_at: dict[str, float] = {}
_auth_backoff_until = 0.0
_auth_backoff_sec = 60.0
_session_signature: tuple[Path, int, int, int, int] | None = None
_cached_session: dict[str, Any] | None = None
_cached_cookies: list[dict[str, Any]] | None = None
_missing_session_warned = False
_last_standby_ids: frozenset[str] | None = None


def _session_dir(override: Path | None = None) -> Path:
    return override if override is not None else Path(os.getenv("DEPOK_SESSION_DIR", ".tmp"))


def _proxy_options() -> dict[str, str]:
    proxy = os.getenv("DEPOK_PROXY_URL", "").strip()
    return {"proxy": proxy} if proxy else {}


def _atomic_write_json(path: Path, data: Any) -> None:
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def _refresh_signature(base: Path) -> None:
    global _session_signature
    try:
        s_stat = (base / "depok_session.json").stat()
        c_stat = (base / "depok_cookies.json").stat()
        _session_signature = (
            base.resolve(),
            s_stat.st_mtime_ns,
            s_stat.st_size,
            c_stat.st_mtime_ns,
            c_stat.st_size,
        )
    except OSError:
        pass


def _load_session_bundle(base: Path) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None]:
    """Auto-reload session/cookies when mtime or size changes, safely ignoring partial writes."""
    global _session_signature, _cached_session, _cached_cookies
    global _auth_backoff_until, _auth_backoff_sec
    session_path = base / "depok_session.json"
    cookies_path = base / "depok_cookies.json"
    try:
        s_stat = session_path.stat()
        c_stat = cookies_path.stat()
        signature = (
            base.resolve(),
            s_stat.st_mtime_ns,
            s_stat.st_size,
            c_stat.st_mtime_ns,
            c_stat.st_size,
        )
    except OSError:
        return None, None

    if signature != _session_signature:
        try:
            session_obj = json.loads(session_path.read_text(encoding="utf-8"))
            cookies_obj = json.loads(cookies_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Partial upload in progress: keep previous valid bundle if available.
            return _cached_session, _cached_cookies
        if not isinstance(session_obj, dict) or not isinstance(cookies_obj, list):
            return _cached_session, _cached_cookies

        if _session_signature is not None and _session_signature[0] == signature[0]:
            log.info("Reloaded Dishub Depok session/cookies after file update in %s", base)
        _session_signature = signature
        _cached_session = session_obj
        _cached_cookies = cookies_obj
        _auth_backoff_until = 0.0
        _auth_backoff_sec = 60.0

    return _cached_session, _cached_cookies


def _session_state(base: Path) -> bool:
    session, cookies = _load_session_bundle(base)
    return session is not None and cookies is not None


def _auth_backoff_active(base: Path) -> bool:
    _load_session_bundle(base)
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
    session, cookies = _load_session_bundle(base)
    if session is None:
        session = _read_json(base / "depok_session.json")
    if cookies is None:
        cookies = _read_json(base / "depok_cookies.json")
    headers: dict[str, str] = {}
    if isinstance(cookies, list):
        pairs = [f"{c['name']}={c['value']}" for c in cookies if isinstance(c, dict) and c.get("name") and c.get("value") is not None]
        if pairs:
            headers["Cookie"] = "; ".join(pairs)
    if isinstance(session, dict) and session.get("user_agent"):
        headers["User-Agent"] = str(session["user_agent"])
    return headers


def _camera_num(cam: CctvCameraSpec) -> str:
    if cam.camera_id.startswith("cam-depok-"):
        return cam.camera_id[len("cam-depok-"):]
    return Path(urlsplit(cam.upstream_stream_url or "").path).stem


def _cookies_jar_from_list(cookies: list[dict[str, Any]] | None) -> httpx.Cookies:
    jar = httpx.Cookies()
    if isinstance(cookies, list):
        for c in cookies:
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None:
                jar.set(
                    str(c["name"]),
                    str(c["value"]),
                    domain=str(c.get("domain") or "dishub.depok.go.id"),
                    path=str(c.get("path") or "/"),
                )
    return jar


def _persist_cookies_if_updated(
    resp: httpx.Response, client: httpx.AsyncClient, path: Path, base: Path
) -> None:
    global _cached_cookies
    if not resp.headers.get("set-cookie"):
        return
    cookies = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path} for c in client.cookies.jar]
    try:
        _atomic_write_json(path, cookies)
        _cached_cookies = cookies
        _refresh_signature(base)
    except OSError as exc:
        log.warning("Unable to persist Depok cookies: %s", exc)


async def maybe_send_depok_heartbeat(cam: CctvCameraSpec, session_dir: Path | None = None) -> None:
    if not is_depok_camera(cam):
        return
    base = _session_dir(session_dir)
    session, cookies = _load_session_bundle(base)
    if session is None or cookies is None or _auth_backoff_active(base):
        return
    if not session.get("_token") or not session.get("client_token"):
        return
    ip = (session.get("ip_map") or {}).get(_camera_num(cam)) if isinstance(session.get("ip_map"), dict) else None
    ip = ip or session.get("ip")
    if not ip:
        return
    ip = str(ip)
    now = time.monotonic()
    if now - _last_heartbeat_at.get(ip, 0.0) < HEARTBEAT_INTERVAL_SEC:
        return
    _last_heartbeat_at[ip] = now
    headers = {
        "User-Agent": str(session.get("user_agent") or "Mozilla/5.0"),
        "Referer": DEPOK_REFERER,
        "Origin": DEPOK_BASE_URL,
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        async with httpx.AsyncClient(
            cookies=_cookies_jar_from_list(cookies),
            headers=headers,
            timeout=5,
            **_proxy_options(),
        ) as client:
            resp = await client.post(
                f"{DEPOK_BASE_URL}/cctv/heartbeat",
                data={"ip": ip, "client_token": session["client_token"], "_token": session["_token"]},
            )
            if resp.status_code in (401, 403, 419):
                _mark_auth_expired()
                log.warning("Depok heartbeat auth expired (HTTP %s); backing off", resp.status_code)
            else:
                _persist_cookies_if_updated(resp, client, base / "depok_cookies.json", base)
    except httpx.HTTPError as exc:
        log.debug("Depok on-demand heartbeat failed for ip=%s: %s", ip, exc)


async def _send_single_heartbeat(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    ip: str,
    token: str,
    csrf: str,
    user_agent: str,
    cookies_path: Path,
    base: Path,
) -> tuple[str, bool]:
    """Send heartbeat for one IP with fault isolation so one failure never blocks others."""
    async with sem:
        try:
            resp = await client.post(
                f"{DEPOK_BASE_URL}/cctv/heartbeat",
                data={"ip": ip, "client_token": token, "_token": csrf},
                headers={
                    "Origin": DEPOK_BASE_URL,
                    "Referer": DEPOK_REFERER,
                    "X-Requested-With": "XMLHttpRequest",
                    "User-Agent": user_agent,
                },
            )
            if resp.status_code in (401, 403, 419):
                _mark_auth_expired()
                log.warning("Depok heartbeat auth expired (HTTP %s) on ip=%s", resp.status_code, ip)
                return ip, False
            if resp.status_code >= 400:
                log.warning("Depok heartbeat HTTP %s for ip=%s", resp.status_code, ip)
                return ip, False
            try:
                body = resp.json()
            except ValueError:
                snippet = resp.text[:120].replace("\n", " ")
                log.warning("Depok heartbeat invalid JSON for ip=%s: %s", ip, snippet)
                return ip, False
            if not isinstance(body, dict) or body.get("success") is False:
                snippet = resp.text[:120].replace("\n", " ")
                log.warning("Depok heartbeat rejected for ip=%s: %s", ip, snippet)
                return ip, False
            _persist_cookies_if_updated(resp, client, cookies_path, base)
            return ip, True
        except httpx.HTTPError as exc:
            log.warning("Depok heartbeat error for ip=%s: %s", ip, exc)
            return ip, False


async def run_depok_keepalive_loop(
    registry: CctvRegistry,
    session_dir: Path | None = None,
    *,
    store: Store | None = None,
    settings: Settings | None = None,
    interval_sec: float = HEARTBEAT_INTERVAL_SEC,
    status_poll_sec: float = HEARTBEAT_INTERVAL_SEC,
    grace_polls: int = HEARTBEAT_GRACE_POLLS,
) -> None:
    global _missing_session_warned, _last_standby_ids, _cached_session
    depok_cameras = {cam.camera_id: cam for cam in registry.cameras.values() if is_depok_camera(cam)}
    if not depok_cameras:
        return
    settings = settings or Settings()
    base = _session_dir(session_dir)
    last_status_poll = -status_poll_sec
    ip_map: dict[str, str] = {}
    live_ips: set[str] = set()
    standby_count = 0
    grace_remaining: dict[str, int] = {}
    last_counts: tuple[int, int] | None = None
    hb_semaphore = asyncio.Semaphore(4)

    while True:
        try:
            session, cookies = _load_session_bundle(base)
            if session is None or cookies is None:
                if not _missing_session_warned:
                    log.info("Depok session files missing; keep-alive waits for upload")
                    _missing_session_warned = True
                await asyncio.sleep(interval_sec)
                continue
            _missing_session_warned = False
            if not session.get("_token"):
                await asyncio.sleep(interval_sec)
                continue
            if _auth_backoff_active(base):
                await asyncio.sleep(min(interval_sec, max(1.0, _auth_backoff_until - time.monotonic())))
                continue

            cookies_path = base / "depok_cookies.json"
            user_agent = str(session.get("user_agent") or "Mozilla/5.0")
            async with httpx.AsyncClient(
                cookies=_cookies_jar_from_list(cookies),
                headers={"User-Agent": user_agent, "Referer": DEPOK_REFERER},
                timeout=8,
                **_proxy_options(),
            ) as client:
                now = time.monotonic()
                if now - last_status_poll >= status_poll_sec:
                    response = await client.get(
                        f"{DEPOK_BASE_URL}/cctv/statuses?_={int(time.time() * 1000)}",
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                    if response.status_code in (401, 403, 419):
                        _mark_auth_expired()
                        log.warning("Depok statuses auth expired (HTTP %s); backing off", response.status_code)
                        await asyncio.sleep(min(interval_sec, 30.0))
                        continue
                    response.raise_for_status()
                    last_status_poll = now
                    _persist_cookies_if_updated(response, client, cookies_path, base)
                    records = response.json().get("cameras") or []
                    ip_map = {
                        str(c["ip"]).replace(".", ""): str(c["ip"]).strip()
                        for c in records
                        if c.get("ip")
                    }
                    by_num = {str(c.get("ip", "")).replace(".", ""): c for c in records if c.get("ip")}
                    standby: set[str] = set()
                    live_ips.clear()
                    for cid, cam in depok_cameras.items():
                        if not is_camera_curated(cam, settings):
                            continue
                        number = _camera_num(cam)
                        record = by_num.get(number, {})
                        ip_val = str(record.get("ip") or ip_map.get(number) or "").strip()
                        exists = int(record.get("exists", 0) or 0) == 1
                        status_on = int(record.get("status_on", 0) or 0) == 1
                        if status_on and exists:
                            state, status = "live", "online"
                            if ip_val:
                                live_ips.add(ip_val)
                                grace_remaining[ip_val] = grace_polls
                        elif status_on:
                            state, status = "standby", "standby"
                            standby.add(cid)
                            if ip_val and grace_remaining.get(ip_val, 0) > 0:
                                grace_remaining[ip_val] -= 1
                                live_ips.add(ip_val)
                        else:
                            state, status = "offline", "offline"
                            if ip_val:
                                grace_remaining.pop(ip_val, None)
                        if store is not None:
                            await asyncio.to_thread(
                                store.set_cctv_health,
                                cid,
                                {
                                    "status": status,
                                    "stream_state": state,
                                    "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                },
                            )
                    standby_count = len(standby)
                    frozen = frozenset(standby)
                    if standby and frozen != _last_standby_ids:
                        log.warning("Depok curated cameras in standby: %s", ", ".join(sorted(standby)))
                    _last_standby_ids = frozen
                    if ip_map and session.get("ip_map") != ip_map:
                        updated_session = dict(session)
                        updated_session["ip_map"] = ip_map
                        try:
                            _atomic_write_json(base / "depok_session.json", updated_session)
                            _cached_session = updated_session
                            _refresh_signature(base)
                        except OSError as exc:
                            log.warning("Unable to persist Depok IP map: %s", exc)

                token = str(session.get("client_token") or f"v_{secrets.token_hex(8)}")
                csrf = str(session["_token"])
                due_ips = [
                    ip
                    for ip in sorted(live_ips)
                    if time.monotonic() - _last_heartbeat_at.get(ip, 0.0) >= interval_sec - 2.0
                ]
                ok_count = 0
                failed_count = 0
                if due_ips:
                    results = await asyncio.gather(
                        *(
                            _send_single_heartbeat(
                                client, hb_semaphore, ip, token, csrf, user_agent, cookies_path, base
                            )
                            for ip in due_ips
                        ),
                        return_exceptions=True,
                    )
                    hb_done_at = time.monotonic()
                    for res in results:
                        if isinstance(res, tuple):
                            ip, ok = res
                            if ok:
                                _last_heartbeat_at[ip] = hb_done_at
                                ok_count += 1
                            else:
                                failed_count += 1
                        else:
                            failed_count += 1

                cur_counts = (len(live_ips), standby_count)
                if due_ips or cur_counts != last_counts:
                    log.info(
                        "Depok heartbeat cycle: targeted=%d ok=%d failed=%d live=%d standby=%d",
                        len(due_ips),
                        ok_count,
                        failed_count,
                        len(live_ips),
                        standby_count,
                    )
                    last_counts = cur_counts
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Depok keep-alive cycle failed: %s", exc)
        await asyncio.sleep(interval_sec)
