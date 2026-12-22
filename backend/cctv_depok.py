"""Session cookie & heartbeat adapter for Dishub Depok CCTV HLS proxy."""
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

from backend.cctv_registry import CctvCameraSpec, CctvRegistry

log = logging.getLogger(__name__)

DEPOK_BASE_URL = "https://dishub.depok.go.id"
DEPOK_REFERER = f"{DEPOK_BASE_URL}/cctv"
HEARTBEAT_INTERVAL_SEC = 20.0

_last_heartbeat_at: dict[str, float] = {}
_auth_backoff_until = 0.0
_auth_backoff_sec = 60.0
_session_signature: tuple[int, int] | None = None
_missing_session_warned = False


def _session_state(base: Path) -> tuple[bool, tuple[int, int] | None]:
    global _session_signature, _auth_backoff_until, _auth_backoff_sec
    session_path, cookies_path = base / "depok_session.json", base / "depok_cookies.json"
    try:
        signature = (session_path.stat().st_mtime_ns, cookies_path.stat().st_mtime_ns)
    except OSError:
        return False, None
    if signature != _session_signature:
        _session_signature = signature
        _auth_backoff_until = 0.0
        _auth_backoff_sec = 60.0
    return True, signature


def _auth_backoff_active(base: Path) -> bool:
    _session_state(base)
    return time.monotonic() < _auth_backoff_until


def _mark_auth_expired() -> None:
    global _auth_backoff_until, _auth_backoff_sec
    _auth_backoff_until = time.monotonic() + _auth_backoff_sec
    _auth_backoff_sec = min(300.0, _auth_backoff_sec * 2)


def _proxy_options() -> dict[str, str]:
    proxy = os.getenv("DEPOK_PROXY_URL", "").strip()
    return {"proxy": proxy} if proxy else {}


def _session_dir(override: Path | None = None) -> Path:
    if override is not None:
        return override
    return Path(os.getenv("DEPOK_SESSION_DIR", ".tmp"))


def is_depok_camera(cam: CctvCameraSpec) -> bool:
    if cam.provider_id == "atcs_depok":
        return True
    url = cam.upstream_stream_url or ""
    return urlsplit(url).netloc.lower() == "dishub.depok.go.id"


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def get_depok_upstream_headers(session_dir: Path | None = None) -> dict[str, str]:
    base = _session_dir(session_dir)
    headers: dict[str, str] = {}

    cookies = _read_json(base / "depok_cookies.json")
    if isinstance(cookies, list) and cookies:
        pairs = [
            f"{c['name']}={c['value']}"
            for c in cookies
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None
        ]
        if pairs:
            headers["Cookie"] = "; ".join(pairs)

    session = _read_json(base / "depok_session.json")
    if isinstance(session, dict) and session.get("user_agent"):
        headers["User-Agent"] = str(session["user_agent"])

    return headers


def _extract_camera_num(cam: CctvCameraSpec) -> str | None:
    if cam.camera_id.startswith("cam-depok-"):
        return cam.camera_id[len("cam-depok-"):]
    url = cam.upstream_stream_url or ""
    name = Path(urlsplit(url).path).stem
    return name or None


def _resolve_camera_ip(cam: CctvCameraSpec, session: dict[str, Any]) -> str | None:
    cam_num = _extract_camera_num(cam)
    session_ip = str(session.get("ip") or "").strip()
    if session_ip and (not cam_num or session_ip.replace(".", "") == cam_num):
        return session_ip
    ip_map = session.get("ip_map")
    if isinstance(ip_map, dict) and cam_num and cam_num in ip_map:
        return str(ip_map[cam_num])
    return None


async def maybe_send_depok_heartbeat(
    cam: CctvCameraSpec,
    session_dir: Path | None = None,
) -> None:
    """Send rate-limited POST /cctv/heartbeat for an active Dishub Depok camera."""
    if not is_depok_camera(cam):
        return

    base = _session_dir(session_dir)
    if not _session_state(base)[0] or _auth_backoff_active(base):
        return
    session = _read_json(base / "depok_session.json")
    if not isinstance(session, dict):
        return

    client_token = session.get("client_token")
    csrf_token = session.get("_token")
    ip = _resolve_camera_ip(cam, session)
    if not (ip and client_token and csrf_token):
        return

    now = time.monotonic()
    last = _last_heartbeat_at.get(ip, 0.0)
    if now - last < HEARTBEAT_INTERVAL_SEC:
        return
    _last_heartbeat_at[ip] = now

    cookies_path = base / "depok_cookies.json"
    cookies_list = _read_json(cookies_path)
    jar = httpx.Cookies()
    if isinstance(cookies_list, list):
        for c in cookies_list:
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None:
                jar.set(
                    str(c["name"]),
                    str(c["value"]),
                    domain=str(c.get("domain") or "dishub.depok.go.id"),
                    path=str(c.get("path") or "/"),
                )

    headers = {
        "User-Agent": str(session.get("user_agent") or "Mozilla/5.0"),
        "Referer": DEPOK_REFERER,
        "Origin": DEPOK_BASE_URL,
        "X-Requested-With": "XMLHttpRequest",
    }

    try:
        async with httpx.AsyncClient(cookies=jar, headers=headers, timeout=5.0, **_proxy_options()) as client:
            resp = await client.post(
                f"{DEPOK_BASE_URL}/cctv/heartbeat",
                data={"ip": ip, "client_token": client_token, "_token": csrf_token},
            )
            if resp.status_code == 200 and resp.headers.get("set-cookie"):
                refreshed = [
                    {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
                    for c in client.cookies.jar
                ]
                try:
                    cookies_path.write_text(json.dumps(refreshed, indent=2), encoding="utf-8")
                except OSError as exc:
                    log.warning("Unable to persist Depok cookies: %s", exc)
            elif resp.status_code in (401, 403, 419):
                _mark_auth_expired()
                log.warning("Depok heartbeat auth expired (HTTP %s); backing off", resp.status_code)
            elif resp.status_code >= 400:
                log.warning("Depok heartbeat returned HTTP %s for ip=%s", resp.status_code, ip)
    except httpx.HTTPError as exc:
        log.debug("Depok heartbeat failed for ip=%s: %s", ip, exc)


def _load_cookies_jar(cookies_path: Path) -> httpx.Cookies:
    jar = httpx.Cookies()
    cookies_list = _read_json(cookies_path)
    if isinstance(cookies_list, list):
        for c in cookies_list:
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None:
                jar.set(
                    str(c["name"]),
                    str(c["value"]),
                    domain=str(c.get("domain") or "dishub.depok.go.id"),
                    path=str(c.get("path") or "/"),
                )
    return jar


def _persist_cookies_if_updated(
    resp: httpx.Response, client: httpx.AsyncClient, cookies_path: Path
) -> None:
    if resp.headers.get("set-cookie"):
        refreshed = [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
            for c in client.cookies.jar
        ]
        try:
            cookies_path.write_text(json.dumps(refreshed, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("Unable to persist Depok cookies: %s", exc)


async def run_depok_keepalive_loop(
    registry: CctvRegistry,
    session_dir: Path | None = None,
    *,
    interval_sec: float = HEARTBEAT_INTERVAL_SEC,
    status_poll_sec: float = 60.0,
) -> None:
    """Keep all currently LIVE (exists=1) Dishub Depok cameras alive via periodic heartbeats."""
    if not any(is_depok_camera(cam) for cam in registry.cameras.values()):
        return

    base = _session_dir(session_dir)
    last_status_poll = 0.0
    active_ips: set[str] = set()
    session_expired_warned = False

    while True:
        try:
            available, _ = _session_state(base)
            if not available:
                global _missing_session_warned
                if not _missing_session_warned:
                    log.info("Depok session files missing; keep-alive is idle until uploaded")
                    _missing_session_warned = True
                await asyncio.sleep(interval_sec)
                continue
            _missing_session_warned = False
            session = _read_json(base / "depok_session.json")
            cookies_path = base / "depok_cookies.json"
            if not isinstance(session, dict) or not cookies_path.is_file():
                await asyncio.sleep(interval_sec)
                continue
            if _auth_backoff_active(base):
                await asyncio.sleep(min(interval_sec, max(1.0, _auth_backoff_until - time.monotonic())))
                continue

            csrf_token = session.get("_token")
            if not csrf_token:
                await asyncio.sleep(interval_sec)
                continue

            client_token = str(session.get("client_token") or f"v_{secrets.token_hex(8)}")
            ua = str(session.get("user_agent") or "Mozilla/5.0")
            jar = _load_cookies_jar(cookies_path)

            async with httpx.AsyncClient(
                cookies=jar,
                headers={"User-Agent": ua, "Referer": DEPOK_REFERER},
                timeout=8.0,
                **_proxy_options(),
            ) as client:
                now_mono = time.monotonic()
                if now_mono - last_status_poll >= status_poll_sec:
                    ts = int(time.time() * 1000)
                    st_resp = await client.get(
                        f"{DEPOK_BASE_URL}/cctv/statuses?_={ts}",
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                    if st_resp.status_code in (401, 403, 419):
                        _mark_auth_expired()
                        if not session_expired_warned:
                            log.warning("Depok session expired (%s); waiting for re-capture.", st_resp.status_code)
                            session_expired_warned = True
                        await asyncio.sleep(status_poll_sec)
                        continue
                    if st_resp.status_code == 200:
                        session_expired_warned = False
                        last_status_poll = now_mono
                        _persist_cookies_if_updated(st_resp, client, cookies_path)
                        cams = st_resp.json().get("cameras") or []
                        active_ips = {
                            str(c["ip"]).strip()
                            for c in cams
                            if c.get("exists") == 1 and c.get("status_on", 1) == 1 and c.get("ip")
                        }

                target_ips = set(active_ips)
                if session.get("ip"):
                    target_ips.add(str(session["ip"]).strip())

                for ip in sorted(target_ips):
                    if time.monotonic() - _last_heartbeat_at.get(ip, 0.0) < (interval_sec - 2.0):
                        continue
                    _last_heartbeat_at[ip] = time.monotonic()
                    hb_resp = await client.post(
                        f"{DEPOK_BASE_URL}/cctv/heartbeat",
                        data={"ip": ip, "client_token": client_token, "_token": csrf_token},
                        headers={"Origin": DEPOK_BASE_URL, "X-Requested-With": "XMLHttpRequest"},
                    )
                    if hb_resp.status_code == 200:
                        _persist_cookies_if_updated(hb_resp, client, cookies_path)
                    elif hb_resp.status_code in (401, 403, 419):
                        _mark_auth_expired()
                        log.warning("Depok heartbeat auth failed (%s); backing off", hb_resp.status_code)
                        break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("Depok keep-alive cycle error: %s", exc)

        await asyncio.sleep(interval_sec)
