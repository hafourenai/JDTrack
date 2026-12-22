"""Session bootstrap, status polling, auto-start, and heartbeat for Dishub Depok."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import threading
import time
import weakref
from contextlib import suppress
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
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEARTBEAT_INTERVAL_SEC = 15.0
STATUS_POLL_INTERVAL_SEC = 20.0
HEARTBEAT_GRACE_POLLS = 3
START_COOLDOWN_SEC = 90.0
MAX_START_PER_CYCLE = 4
DEFAULT_MAX_WARM_CAMERAS = 10
DEFAULT_VIEWER_LEASE_SEC = 60.0
DEFAULT_WAKE_COOLDOWN_SEC = 15.0

_CSRF_PATTERNS = (
    re.compile(r'<meta[^>]+name=["\']csrf-token["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']csrf-token["\']', re.I),
    re.compile(r'<input[^>]+name=["\']_token["\'][^>]+value=["\']([^"\']+)["\']', re.I),
    re.compile(r'<input[^>]+value=["\']([^"\']+)["\'][^>]+name=["\']_token["\']', re.I),
)

_file_lock = threading.Lock()
_state_lock = threading.Lock()
_last_heartbeat_at: dict[str, float] = {}
_viewer_leases: dict[str, float] = {}
_leased_ips: dict[str, str] = {}
_on_demand_started_at: dict[str, float] = {}
_camera_status_cache: dict[str, dict[str, Any]] = {}
_wake_locks_by_loop: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)
_auth_backoff_until = 0.0
_auth_backoff_sec = 60.0
_session_signature: tuple[Path, int, int, int, int] | None = None
_cached_session: dict[str, Any] | None = None
_cached_cookies: list[dict[str, Any]] | None = None
_missing_session_warned = False
_last_standby_ids: frozenset[str] | None = None


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float, *, minimum: float = 1.0) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        log.warning("Invalid float for %s=%r; using default %.1f", name, raw, default)
        return default


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        log.warning("Invalid int for %s=%r; using default %d", name, raw, default)
        return default


def _session_dir(override: Path | None = None) -> Path:
    return override if override is not None else Path(os.getenv("DEPOK_SESSION_DIR", ".tmp"))


def _proxy_options() -> dict[str, str]:
    proxy = os.getenv("DEPOK_PROXY_URL", "").strip()
    return {"proxy": proxy} if proxy else {}


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _refresh_signature_locked(base: Path) -> None:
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
    with _file_lock:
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


def _reset_auth_backoff() -> None:
    global _auth_backoff_until, _auth_backoff_sec
    _auth_backoff_until = 0.0
    _auth_backoff_sec = 60.0


def is_depok_camera(cam: CctvCameraSpec) -> bool:
    return cam.provider_id == "atcs_depok" or urlsplit(cam.upstream_stream_url or "").netloc.lower() == "dishub.depok.go.id"


def is_depok_auto_start_enabled() -> bool:
    return _env_bool("DEPOK_AUTO_START", False)


def reset_depok_runtime_state() -> None:
    """Clear cached session, heartbeat timestamps, viewer leases, and status cache."""
    global _session_signature, _cached_session, _cached_cookies, _missing_session_warned, _last_standby_ids
    _last_heartbeat_at.clear()
    with _state_lock:
        _viewer_leases.clear()
        _leased_ips.clear()
        _on_demand_started_at.clear()
        _camera_status_cache.clear()
    _session_signature = None
    _cached_session = None
    _cached_cookies = None
    _missing_session_warned = False
    _last_standby_ids = None
    _reset_auth_backoff()


def _get_wake_lock(camera_id: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    with _state_lock:
        locks = _wake_locks_by_loop.get(loop)
        if locks is None:
            locks = {}
            _wake_locks_by_loop[loop] = locks
        lock = locks.get(camera_id)
        if lock is None:
            lock = asyncio.Lock()
            locks[camera_id] = lock
        return lock


def touch_depok_viewer_lease(cam: CctvCameraSpec, *, lease_sec: float | None = None) -> float:
    """Register or extend an active viewer lease for a Dishub Depok camera."""
    if not is_depok_camera(cam):
        return 0.0
    ttl = (
        lease_sec
        if lease_sec is not None
        else _env_float("DEPOK_VIEWER_LEASE_SEC", DEFAULT_VIEWER_LEASE_SEC, minimum=5.0)
    )
    expires_at = time.monotonic() + max(0.0, ttl)
    with _state_lock:
        _viewer_leases[cam.camera_id] = expires_at
        cached = _camera_status_cache.get(cam.camera_id)
        if cached and cached.get("ip"):
            _leased_ips[cam.camera_id] = str(cached["ip"])
    return expires_at


def _is_target_camera(cam: CctvCameraSpec, settings: Settings, target_mode: str) -> bool:
    if target_mode == "enabled":
        return cam.enabled
    return is_camera_curated(cam, settings)


def _is_allowed_m3u8_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc.lower() == "dishub.depok.go.id"
        and parsed.path.lower().endswith(".m3u8")
    )


def _extract_csrf_token(html: str) -> str:
    for pattern in _CSRF_PATTERNS:
        match = pattern.search(html)
        if match and match.group(1).strip():
            return match.group(1).strip()
    return ""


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
        pairs = [
            f"{c['name']}={c['value']}"
            for c in cookies
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None
        ]
        if pairs:
            headers["Cookie"] = "; ".join(pairs)
    if isinstance(session, dict) and session.get("user_agent"):
        headers["User-Agent"] = str(session["user_agent"])
    return headers


def _camera_num(cam: CctvCameraSpec) -> str:
    if cam.camera_id.startswith("cam-depok-"):
        return cam.camera_id[len("cam-depok-"):]
    return Path(urlsplit(cam.upstream_stream_url or "").path).stem


def _cookies_list_from_jar(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    return [
        {
            "name": c.name,
            "value": c.value,
            "domain": c.domain or "dishub.depok.go.id",
            "path": c.path or "/",
        }
        for c in client.cookies.jar
    ]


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


def _persist_client_cookies(client: httpx.AsyncClient, path: Path, base: Path) -> None:
    global _cached_cookies
    cookies = _cookies_list_from_jar(client)
    if not cookies:
        return
    with _file_lock:
        try:
            _atomic_write_json(path, cookies)
            _cached_cookies = cookies
            _refresh_signature_locked(base)
        except OSError as exc:
            log.warning("Unable to persist Depok cookies: %s", exc)


def _persist_cookies_if_updated(
    resp: httpx.Response, client: httpx.AsyncClient, path: Path, base: Path
) -> None:
    if not resp.headers.get("set-cookie"):
        return
    _persist_client_cookies(client, path, base)


def _persist_session(path: Path, session_obj: dict[str, Any], base: Path) -> None:
    global _cached_session
    with _file_lock:
        try:
            _atomic_write_json(path, session_obj)
            _cached_session = session_obj
            _refresh_signature_locked(base)
        except OSError as exc:
            log.warning("Unable to persist Depok session: %s", exc)


async def _bootstrap_session(
    base: Path, existing_session: dict[str, Any] | None = None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]] | None]:
    """Fetch GET /cctv to obtain fresh Laravel session cookies and CSRF token without a browser."""
    global _cached_session, _cached_cookies
    user_agent = str((existing_session or {}).get("user_agent") or DEFAULT_USER_AGENT)
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=12,
            follow_redirects=True,
            **_proxy_options(),
        ) as client:
            resp = await client.get(DEPOK_REFERER)
            if resp.status_code >= 400:
                log.warning("Depok session bootstrap failed: HTTP %s", resp.status_code)
                _mark_auth_expired()
                return None, None
            csrf = _extract_csrf_token(resp.text)
            cookies = _cookies_list_from_jar(client)
            if not csrf or not cookies:
                log.warning(
                    "Depok session bootstrap incomplete: csrf_len=%d cookies=%d",
                    len(csrf),
                    len(cookies),
                )
                _mark_auth_expired()
                return None, None
    except httpx.HTTPError as exc:
        log.warning("Depok session bootstrap network error: %s", exc)
        _mark_auth_expired()
        return None, None

    prev = existing_session if isinstance(existing_session, dict) else {}
    existing_urls = [u for u in (prev.get("m3u8_urls") or []) if isinstance(u, str) and u]
    existing_ip_map = (
        {str(k): str(v) for k, v in prev["ip_map"].items() if k and v}
        if isinstance(prev.get("ip_map"), dict)
        else {}
    )
    session_obj: dict[str, Any] = {
        "m3u8_urls": existing_urls,
        "ip": prev.get("ip"),
        "client_token": str(prev.get("client_token") or f"v_{secrets.token_hex(8)}"),
        "_token": csrf,
        "user_agent": user_agent,
        "ip_map": existing_ip_map,
    }
    with _file_lock:
        try:
            _atomic_write_json(base / "depok_cookies.json", cookies)
            _atomic_write_json(base / "depok_session.json", session_obj)
            _cached_cookies = cookies
            _cached_session = session_obj
            _refresh_signature_locked(base)
        except OSError as exc:
            log.warning("Unable to persist bootstrapped Depok session: %s", exc)
            return None, None
    _reset_auth_backoff()
    log.info("Bootstrapped fresh Dishub Depok session (cookies=%d)", len(cookies))
    return session_obj, cookies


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
    if ip in _last_heartbeat_at and now - _last_heartbeat_at[ip] < HEARTBEAT_INTERVAL_SEC:
        return
    _last_heartbeat_at[ip] = now
    headers = {
        "User-Agent": str(session.get("user_agent") or DEFAULT_USER_AGENT),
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


async def _start_single_stream(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    ip: str,
    nama: str,
    token: str,
    csrf: str,
    user_agent: str,
) -> tuple[str, str, str | None, bool]:
    """Trigger Dishub Depok on-demand transcoder for one camera."""
    async with sem:
        try:
            resp = await client.post(
                f"{DEPOK_BASE_URL}/cctv/start-stream",
                data={"ip": ip, "nama": nama, "client_token": token, "_token": csrf},
                headers={
                    "Origin": DEPOK_BASE_URL,
                    "Referer": DEPOK_REFERER,
                    "X-Requested-With": "XMLHttpRequest",
                    "User-Agent": user_agent,
                },
            )
            if resp.status_code in (401, 403, 419):
                log.warning("Depok start-stream auth expired (HTTP %s) on ip=%s", resp.status_code, ip)
                return ip, "auth_expired", None, False
            got_cookie = bool(resp.headers.get("set-cookie"))
            if resp.status_code >= 400:
                log.warning("Depok start-stream HTTP %s for ip=%s", resp.status_code, ip)
                return ip, "error", None, got_cookie
            try:
                body = resp.json()
            except ValueError:
                snippet = resp.text[:120].replace("\n", " ")
                log.warning("Depok start-stream invalid JSON for ip=%s: %s", ip, snippet)
                return ip, "error", None, got_cookie
            if not isinstance(body, dict) or body.get("success") is not True:
                snippet = resp.text[:120].replace("\n", " ")
                log.warning("Depok start-stream rejected for ip=%s: %s", ip, snippet)
                return ip, "rejected", None, got_cookie
            status_val = str(body.get("status") or "").strip().lower()
            raw_url = str(body.get("url") or "").strip()
            valid_url = raw_url if raw_url and _is_allowed_m3u8_url(raw_url) else None
            if status_val in ("ready", "starting"):
                log.info("Depok start-stream %s for ip=%s (%s)", status_val, ip, nama)
                return ip, status_val, valid_url, got_cookie
            snippet = resp.text[:120].replace("\n", " ")
            log.warning("Depok start-stream unexpected status for ip=%s: %s", ip, snippet)
            return ip, "rejected", valid_url, got_cookie
        except httpx.HTTPError as exc:
            log.warning("Depok start-stream error for ip=%s: %s", ip, exc)
            return ip, "error", None, False


async def _send_single_heartbeat(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    ip: str,
    token: str,
    csrf: str,
    user_agent: str,
    cookies_path: Path | None = None,
    base: Path | None = None,
) -> tuple[str, bool]:
    """Backward-compatible single heartbeat wrapper returning (ip, ok)."""
    ip, ok, auth_expired, got_cookie = await _send_single_heartbeat_detailed(
        client, sem, ip, token, csrf, user_agent
    )
    if auth_expired:
        _mark_auth_expired()
    elif got_cookie and cookies_path is not None and base is not None:
        _persist_client_cookies(client, cookies_path, base)
    return ip, ok


async def _send_single_heartbeat_detailed(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    ip: str,
    token: str,
    csrf: str,
    user_agent: str,
) -> tuple[str, bool, bool, bool]:
    """Send heartbeat for one IP with fault isolation. Returns (ip, ok, auth_expired, got_cookie)."""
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
                log.warning("Depok heartbeat auth expired (HTTP %s) on ip=%s", resp.status_code, ip)
                return ip, False, True, False
            got_cookie = bool(resp.headers.get("set-cookie"))
            if resp.status_code >= 400:
                log.warning("Depok heartbeat HTTP %s for ip=%s", resp.status_code, ip)
                return ip, False, False, got_cookie
            try:
                body = resp.json()
            except ValueError:
                snippet = resp.text[:120].replace("\n", " ")
                log.warning("Depok heartbeat invalid JSON for ip=%s: %s", ip, snippet)
                return ip, False, False, got_cookie
            if not isinstance(body, dict) or body.get("success") is False:
                snippet = resp.text[:120].replace("\n", " ")
                log.warning("Depok heartbeat rejected for ip=%s: %s", ip, snippet)
                return ip, False, False, got_cookie
            return ip, True, False, got_cookie
        except httpx.HTTPError as exc:
            log.warning("Depok heartbeat error for ip=%s: %s", ip, exc)
            return ip, False, False, False


async def _stop_single_stream(
    client: httpx.AsyncClient,
    ip: str,
    token: str,
    csrf: str,
    user_agent: str,
) -> bool:
    """Best-effort release of an upstream Dishub Depok stream slot."""
    try:
        resp = await client.post(
            f"{DEPOK_BASE_URL}/cctv/stop-stream",
            data={"ip": ip, "client_token": token, "_token": csrf},
            headers={
                "Origin": DEPOK_BASE_URL,
                "Referer": DEPOK_REFERER,
                "X-Requested-With": "XMLHttpRequest",
                "User-Agent": user_agent,
            },
        )
        if resp.status_code < 400:
            log.info("Depok stop-stream sent for ip=%s", ip)
            return True
        log.debug("Depok stop-stream HTTP %s for ip=%s", resp.status_code, ip)
    except Exception as exc:
        log.debug("Depok stop-stream failed for ip=%s: %s", ip, exc)
    return False


async def request_depok_camera_wake(
    cam: CctvCameraSpec,
    session_dir: Path | None = None,
    store: Store | None = None,
) -> str:
    """Wake a standby Dishub Depok camera on demand with lease & per-camera coalescing.

    Returns one of: 'ready', 'starting', 'offline', 'unavailable'.
    """
    if not is_depok_camera(cam) or not cam.enabled:
        return "unavailable"

    lock = _get_wake_lock(cam.camera_id)
    async with lock:
        with _state_lock:
            cached = dict(_camera_status_cache.get(cam.camera_id) or {})
        store_health: dict[str, Any] = {}
        if store is not None:
            try:
                store_health = (await asyncio.to_thread(store.cctv_health)).get(cam.camera_id, {})
            except Exception:
                store_health = {}

        if cached.get("status_on") is False or store_health.get("stream_state") == "offline" or store_health.get("status") == "offline":
            return "offline"

        touch_depok_viewer_lease(cam)

        wake_cooldown = _env_float("DEPOK_WAKE_COOLDOWN_SEC", DEFAULT_WAKE_COOLDOWN_SEC, minimum=1.0)
        now = time.monotonic()
        with _state_lock:
            last_wake = _on_demand_started_at.get(cam.camera_id)
        if last_wake is not None and now - last_wake < wake_cooldown:
            return "starting"

        base = _session_dir(session_dir)
        do_auto_bootstrap = _env_bool("DEPOK_AUTO_BOOTSTRAP", False)
        session, cookies = _load_session_bundle(base)
        if session is None or cookies is None or not session.get("_token"):
            if do_auto_bootstrap and not _auth_backoff_active(base):
                session, cookies = await _bootstrap_session(base, existing_session=session)
            if session is None or cookies is None or not session.get("_token"):
                return "unavailable"
        elif _auth_backoff_active(base) and not do_auto_bootstrap:
            return "unavailable"

        cam_num = _camera_num(cam)
        ip = str(
            cached.get("ip")
            or (session.get("ip_map") or {}).get(cam_num)
            or ""
        ).strip()
        nama = str(cached.get("nama") or cam.name or "").strip()
        user_agent = str(session.get("user_agent") or DEFAULT_USER_AGENT)
        token = str(session.get("client_token") or f"v_{secrets.token_hex(8)}")
        csrf = str(session["_token"])
        cookies_path = base / "depok_cookies.json"
        session_path = base / "depok_session.json"

        try:
            async with httpx.AsyncClient(
                cookies=_cookies_jar_from_list(cookies),
                headers={"User-Agent": user_agent, "Referer": DEPOK_REFERER},
                timeout=8,
                **_proxy_options(),
            ) as client:
                if not ip:
                    st_resp = await client.get(
                        f"{DEPOK_BASE_URL}/cctv/statuses?_={int(time.time() * 1000)}",
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                    if st_resp.status_code in (401, 403, 419):
                        if do_auto_bootstrap:
                            boot_s, boot_c = await _bootstrap_session(base, existing_session=session)
                            if boot_s is None or boot_c is None:
                                return "unavailable"
                            session, cookies = boot_s, boot_c
                            csrf = str(session["_token"])
                            token = str(session.get("client_token") or token)
                            user_agent = str(session.get("user_agent") or user_agent)
                            async with httpx.AsyncClient(
                                cookies=_cookies_jar_from_list(cookies),
                                headers={"User-Agent": user_agent, "Referer": DEPOK_REFERER},
                                timeout=8,
                                **_proxy_options(),
                            ) as retry_client:
                                st_resp = await retry_client.get(
                                    f"{DEPOK_BASE_URL}/cctv/statuses?_={int(time.time() * 1000)}",
                                    headers={"X-Requested-With": "XMLHttpRequest"},
                                )
                                if st_resp.status_code >= 400:
                                    return "unavailable"
                                _persist_cookies_if_updated(st_resp, retry_client, cookies_path, base)
                        else:
                            _mark_auth_expired()
                            return "unavailable"
                    elif st_resp.status_code >= 400:
                        return "unavailable"
                    else:
                        _persist_cookies_if_updated(st_resp, client, cookies_path, base)

                    records = st_resp.json().get("cameras") or []
                    ip_map = {
                        str(c["ip"]).replace(".", ""): str(c["ip"]).strip()
                        for c in records
                        if isinstance(c, dict) and c.get("ip")
                    }
                    by_num = {
                        str(c["ip"]).replace(".", ""): c
                        for c in records
                        if isinstance(c, dict) and c.get("ip")
                    }
                    rec = by_num.get(cam_num, {})
                    if ip_map:
                        updated_session = dict(session)
                        updated_session["ip_map"] = ip_map
                        updated_session["client_token"] = token
                        _persist_session(session_path, updated_session, base)
                        session = updated_session
                    ip = str(rec.get("ip") or ip_map.get(cam_num) or "").strip()
                    nama = str(rec.get("nama_cctv") or nama).strip()
                    status_on = int(rec.get("status_on", 0) or 0) == 1
                    exists = int(rec.get("exists", 0) or 0) == 1
                    if rec:
                        with _state_lock:
                            _camera_status_cache[cam.camera_id] = {
                                "ip": ip,
                                "nama": nama,
                                "status_on": status_on,
                                "exists": exists,
                                "updated_at": time.monotonic(),
                            }
                        if not status_on:
                            with _state_lock:
                                _viewer_leases.pop(cam.camera_id, None)
                                _leased_ips.pop(cam.camera_id, None)
                            if store is not None:
                                await asyncio.to_thread(
                                    store.set_cctv_health,
                                    cam.camera_id,
                                    {
                                        "status": "offline",
                                        "stream_state": "offline",
                                        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                    },
                                )
                            return "offline"
                        if exists:
                            with _state_lock:
                                _leased_ips[cam.camera_id] = ip
                            if store is not None:
                                await asyncio.to_thread(
                                    store.set_cctv_health,
                                    cam.camera_id,
                                    {
                                        "status": "online",
                                        "stream_state": "live",
                                        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                    },
                                )
                            return "ready"
                    if not ip:
                        return "unavailable"

                with _state_lock:
                    _leased_ips[cam.camera_id] = ip

                _, status_str, m3u8_url, got_cookie = await _start_single_stream(
                    client, asyncio.Semaphore(1), ip, nama, token, csrf, user_agent
                )
                if got_cookie:
                    _persist_client_cookies(client, cookies_path, base)

                if status_str == "auth_expired":
                    if do_auto_bootstrap:
                        boot_s, boot_c = await _bootstrap_session(base, existing_session=session)
                        if boot_s is None or boot_c is None:
                            return "unavailable"
                        session, cookies = boot_s, boot_c
                        csrf = str(session["_token"])
                        token = str(session.get("client_token") or token)
                        user_agent = str(session.get("user_agent") or user_agent)
                        async with httpx.AsyncClient(
                            cookies=_cookies_jar_from_list(cookies),
                            headers={"User-Agent": user_agent, "Referer": DEPOK_REFERER},
                            timeout=8,
                            **_proxy_options(),
                        ) as retry_client:
                            _, status_str, m3u8_url, got_cookie = await _start_single_stream(
                                retry_client, asyncio.Semaphore(1), ip, nama, token, csrf, user_agent
                            )
                            if got_cookie:
                                _persist_client_cookies(retry_client, cookies_path, base)
                    else:
                        _mark_auth_expired()
                        return "unavailable"

                if m3u8_url:
                    cur_urls = [u for u in (session.get("m3u8_urls") or []) if isinstance(u, str) and u]
                    if m3u8_url not in cur_urls:
                        cur_urls.append(m3u8_url)
                        updated_session = dict(session)
                        updated_session["m3u8_urls"] = cur_urls
                        updated_session["client_token"] = token
                        _persist_session(session_path, updated_session, base)

                if status_str == "ready":
                    with _state_lock:
                        _on_demand_started_at[cam.camera_id] = time.monotonic()
                        _camera_status_cache[cam.camera_id] = {
                            "ip": ip,
                            "nama": nama,
                            "status_on": True,
                            "exists": True,
                            "updated_at": time.monotonic(),
                        }
                    if store is not None:
                        await asyncio.to_thread(
                            store.set_cctv_health,
                            cam.camera_id,
                            {
                                "status": "online",
                                "stream_state": "live",
                                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            },
                        )
                    return "ready"
                if status_str == "starting":
                    with _state_lock:
                        _on_demand_started_at[cam.camera_id] = time.monotonic()
                        _camera_status_cache[cam.camera_id] = {
                            "ip": ip,
                            "nama": nama,
                            "status_on": True,
                            "exists": False,
                            "updated_at": time.monotonic(),
                        }
                    if store is not None:
                        await asyncio.to_thread(
                            store.set_cctv_health,
                            cam.camera_id,
                            {
                                "status": "standby",
                                "stream_state": "starting",
                                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            },
                        )
                    return "starting"
                return "unavailable"
        except httpx.HTTPError as exc:
            log.warning("Depok on-demand wake failed for %s (ip=%s): %s", cam.camera_id, ip or "?", exc)
            return "unavailable"


async def run_depok_keepalive_loop(
    registry: CctvRegistry,
    session_dir: Path | None = None,
    *,
    store: Store | None = None,
    settings: Settings | None = None,
    interval_sec: float | None = None,
    status_poll_sec: float | None = None,
    grace_polls: int = HEARTBEAT_GRACE_POLLS,
    auto_bootstrap: bool | None = None,
    auto_start: bool | None = None,
    start_cooldown_sec: float | None = None,
    max_start_per_cycle: int | None = None,
    max_warm_cameras: int | None = None,
    target_mode: str | None = None,
) -> None:
    global _missing_session_warned, _last_standby_ids
    depok_cameras = {cam.camera_id: cam for cam in registry.cameras.values() if is_depok_camera(cam)}
    if not depok_cameras:
        return

    settings = settings or Settings()
    base = _session_dir(session_dir)
    hb_interval = (
        interval_sec
        if interval_sec is not None
        else _env_float("DEPOK_HEARTBEAT_INTERVAL_SEC", HEARTBEAT_INTERVAL_SEC, minimum=10.0)
    )
    poll_interval = (
        status_poll_sec
        if status_poll_sec is not None
        else _env_float("DEPOK_STATUS_POLL_SEC", STATUS_POLL_INTERVAL_SEC, minimum=15.0)
    )
    do_auto_bootstrap = _env_bool("DEPOK_AUTO_BOOTSTRAP", False) if auto_bootstrap is None else auto_bootstrap
    do_auto_start = _env_bool("DEPOK_AUTO_START", False) if auto_start is None else auto_start
    cooldown_sec = (
        start_cooldown_sec
        if start_cooldown_sec is not None
        else _env_float("DEPOK_START_COOLDOWN_SEC", START_COOLDOWN_SEC, minimum=15.0)
    )
    max_starts = (
        max_start_per_cycle
        if max_start_per_cycle is not None
        else _env_int("DEPOK_MAX_START_PER_CYCLE", MAX_START_PER_CYCLE, minimum=1)
    )
    max_warm = (
        max(0, max_warm_cameras)
        if max_warm_cameras is not None
        else _env_int("DEPOK_MAX_WARM_CAMERAS", DEFAULT_MAX_WARM_CAMERAS, minimum=0)
    )
    resolved_target_mode = (target_mode or os.getenv("DEPOK_TARGET_MODE", "featured")).strip().lower()
    if resolved_target_mode not in ("featured", "enabled"):
        log.warning("Invalid DEPOK_TARGET_MODE=%r; falling back to 'featured'", resolved_target_mode)
        resolved_target_mode = "featured"

    def select_warm_ids(known_status: dict[str, dict[str, Any]]) -> set[str]:
        if max_warm <= 0:
            return set()
        featured_cids = [
            cid for cid, cam in depok_cameras.items()
            if cam.enabled and is_camera_curated(cam, settings)
        ]
        ordered = list(featured_cids)
        if resolved_target_mode == "enabled":
            featured_set = set(featured_cids)
            ordered.extend(
                cid for cid, cam in depok_cameras.items()
                if cam.enabled and cid not in featured_set
            )
        selected: list[str] = []
        for cid in ordered:
            rec = known_status.get(cid)
            if rec is not None and rec.get("status_on") is False:
                continue
            selected.append(cid)
            if len(selected) >= max_warm:
                break
        return set(selected)

    last_status_poll = -poll_interval
    last_bootstrap_attempt: float | None = None
    ip_map: dict[str, str] = {}
    warm_ids: set[str] = select_warm_ids({})
    warm_live_ips: set[str] = set()
    active_tracked_leases: set[str] = set()
    standby_queue: list[tuple[str, str, str]] = []
    standby_count = 0
    grace_remaining: dict[str, int] = {}
    last_start_attempt: dict[str, float] = {}
    last_counts: tuple[int, int, int, int] | None = None
    hb_semaphore = asyncio.Semaphore(4)
    start_semaphore = asyncio.Semaphore(2)

    while True:
        cycle_start = time.monotonic()
        try:
            session, cookies = _load_session_bundle(base)
            missing_or_incomplete = session is None or cookies is None or not session.get("_token")
            if missing_or_incomplete:
                if do_auto_bootstrap:
                    if _auth_backoff_active(base):
                        await asyncio.sleep(min(hb_interval, max(1.0, _auth_backoff_until - time.monotonic())))
                        continue
                    last_bootstrap_attempt = time.monotonic()
                    session, cookies = await _bootstrap_session(base, existing_session=session)
                    if session is None or cookies is None:
                        await asyncio.sleep(min(hb_interval, max(1.0, _auth_backoff_until - time.monotonic())))
                        continue
                    last_status_poll = -poll_interval
                else:
                    if not _missing_session_warned:
                        log.info("Depok session files missing; keep-alive waits for upload")
                        _missing_session_warned = True
                    await asyncio.sleep(hb_interval)
                    continue
            _missing_session_warned = False

            if _auth_backoff_active(base):
                if do_auto_bootstrap and (
                    last_bootstrap_attempt is None or time.monotonic() - last_bootstrap_attempt >= 60.0
                ):
                    last_bootstrap_attempt = time.monotonic()
                    boot_s, boot_c = await _bootstrap_session(base, existing_session=session)
                    if boot_s is not None and boot_c is not None:
                        session, cookies = boot_s, boot_c
                        last_status_poll = -poll_interval
                    else:
                        await asyncio.sleep(min(hb_interval, max(1.0, _auth_backoff_until - time.monotonic())))
                        continue
                else:
                    await asyncio.sleep(min(hb_interval, max(1.0, _auth_backoff_until - time.monotonic())))
                    continue

            cookies_path = base / "depok_cookies.json"
            session_path = base / "depok_session.json"
            user_agent = str(session.get("user_agent") or DEFAULT_USER_AGENT)
            token = str(session.get("client_token") or f"v_{secrets.token_hex(8)}")
            csrf = str(session["_token"])
            current_m3u8 = [str(u) for u in (session.get("m3u8_urls") or []) if isinstance(u, str) and u]
            cookies_dirty = False
            session_dirty = False
            needs_rebootstrap = False
            just_started_ips: set[str] = set()
            started_count = 0
            stopped_count = 0

            async with httpx.AsyncClient(
                cookies=_cookies_jar_from_list(cookies),
                headers={"User-Agent": user_agent, "Referer": DEPOK_REFERER},
                timeout=10,
                **_proxy_options(),
            ) as client:
                now = time.monotonic()
                if now - last_status_poll >= max(0.0, poll_interval - 1.5):
                    response = await client.get(
                        f"{DEPOK_BASE_URL}/cctv/statuses?_={int(time.time() * 1000)}",
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                    if response.status_code in (401, 403, 419):
                        needs_rebootstrap = True
                        log.warning("Depok statuses auth expired (HTTP %s)", response.status_code)
                    else:
                        response.raise_for_status()
                        last_status_poll = now
                        cookies_dirty |= bool(response.headers.get("set-cookie"))
                        records = response.json().get("cameras") or []
                        ip_map = {
                            str(c["ip"]).replace(".", ""): str(c["ip"]).strip()
                            for c in records
                            if isinstance(c, dict) and c.get("ip")
                        }
                        by_num = {
                            str(c.get("ip", "")).replace(".", ""): c
                            for c in records
                            if isinstance(c, dict) and c.get("ip")
                        }
                        new_status_cache: dict[str, dict[str, Any]] = {}
                        for cid, cam in depok_cameras.items():
                            if not cam.enabled:
                                continue
                            number = _camera_num(cam)
                            record = by_num.get(number, {})
                            ip_val = str(record.get("ip") or ip_map.get(number) or "").strip()
                            nama_val = str(record.get("nama_cctv") or cam.name or "").strip()
                            exists = int(record.get("exists", 0) or 0) == 1
                            status_on = int(record.get("status_on", 0) or 0) == 1
                            new_status_cache[cid] = {
                                "ip": ip_val,
                                "nama": nama_val,
                                "status_on": status_on,
                                "exists": exists,
                                "updated_at": now,
                            }
                        with _state_lock:
                            _camera_status_cache.update(new_status_cache)
                            for cid, info in new_status_cache.items():
                                if info["ip"] and cid in _viewer_leases:
                                    _leased_ips[cid] = info["ip"]

                        warm_ids = select_warm_ids(new_status_cache)
                        standby: set[str] = set()
                        standby_queue = []
                        warm_live_ips.clear()
                        with _state_lock:
                            wake_times = dict(_on_demand_started_at)

                        for cid, info in new_status_cache.items():
                            ip_val = info["ip"]
                            nama_val = info["nama"]
                            exists = info["exists"]
                            status_on = info["status_on"]
                            if status_on and exists:
                                state, status = "live", "online"
                                if cid in warm_ids and ip_val:
                                    warm_live_ips.add(ip_val)
                                    grace_remaining[ip_val] = grace_polls
                            elif status_on:
                                recently_woken = (
                                    (cid in wake_times and now - wake_times[cid] < 25.0)
                                    or (ip_val in last_start_attempt and now - last_start_attempt[ip_val] < 25.0)
                                )
                                state = "starting" if recently_woken else "standby"
                                status = "standby"
                                if cid in warm_ids:
                                    standby.add(cid)
                                    if ip_val:
                                        standby_queue.append((cid, ip_val, nama_val))
                                        if grace_remaining.get(ip_val, 0) > 0:
                                            grace_remaining[ip_val] -= 1
                                            warm_live_ips.add(ip_val)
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
                            log.warning("Depok warm cameras in standby: %s", ", ".join(sorted(standby)))
                        _last_standby_ids = frozen
                        if ip_map and session.get("ip_map") != ip_map:
                            session_dirty = True

                # Process viewer leases: release expired non-warm leases with stop-stream.
                lease_now = time.monotonic()
                with _state_lock:
                    active_leased_ids = {cid for cid, exp in _viewer_leases.items() if exp > lease_now}
                    expired_ids = {cid for cid, exp in _viewer_leases.items() if exp <= lease_now}
                    for cid in expired_ids:
                        _viewer_leases.pop(cid, None)
                    expired_to_release = (expired_ids | (active_tracked_leases - active_leased_ids)) - warm_ids
                    active_tracked_leases = set(active_leased_ids)
                    cached_snapshot = dict(_camera_status_cache)
                    leased_ip_snapshot = dict(_leased_ips)

                for cid in sorted(expired_to_release):
                    cam = depok_cameras.get(cid)
                    ip_val = (
                        leased_ip_snapshot.get(cid)
                        or (cached_snapshot.get(cid) or {}).get("ip")
                        or (ip_map.get(_camera_num(cam)) if cam else "")
                        or ""
                    )
                    with _state_lock:
                        _leased_ips.pop(cid, None)
                        _on_demand_started_at.pop(cid, None)
                    if ip_val:
                        grace_remaining.pop(ip_val, None)
                        _last_heartbeat_at.pop(ip_val, None)
                        if not needs_rebootstrap:
                            await _stop_single_stream(client, ip_val, token, csrf, user_agent)
                            stopped_count += 1
                    info = cached_snapshot.get(cid) or {}
                    if store is not None and info.get("status_on") is not False:
                        await asyncio.to_thread(
                            store.set_cctv_health,
                            cid,
                            {
                                "status": "standby",
                                "stream_state": "standby",
                                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            },
                        )

                # Build combined heartbeat targets: warm core + active leased cameras.
                warm_hb_ips = set(warm_live_ips)
                leased_hb_ips: set[str] = set()
                for cid in active_leased_ids:
                    if cid in warm_ids:
                        continue
                    info = cached_snapshot.get(cid) or {}
                    if info.get("status_on") is False:
                        continue
                    cam = depok_cameras.get(cid)
                    ip_val = str(
                        leased_ip_snapshot.get(cid)
                        or info.get("ip")
                        or (ip_map.get(_camera_num(cam)) if cam else "")
                        or ""
                    ).strip()
                    if ip_val:
                        leased_hb_ips.add(ip_val)

                # Background auto-start strictly capped to DEPOK_MAX_WARM_CAMERAS.
                if do_auto_start and standby_queue and not needs_rebootstrap:
                    available_warm_slots = max(0, max_warm - len(warm_hb_ips))
                    start_limit = min(max_starts, available_warm_slots)
                    if start_limit > 0:
                        check_now = time.monotonic()
                        start_candidates = [
                            (cid, ip, nama)
                            for cid, ip, nama in standby_queue
                            if cid in warm_ids
                            and (
                                ip not in last_start_attempt
                                or check_now - last_start_attempt[ip] >= cooldown_sec
                            )
                        ][:start_limit]
                        if start_candidates:
                            start_results = await asyncio.gather(
                                *(
                                    _start_single_stream(
                                        client, start_semaphore, ip, nama, token, csrf, user_agent
                                    )
                                    for _cid, ip, nama in start_candidates
                                ),
                                return_exceptions=True,
                            )
                            started_at = time.monotonic()
                            cid_by_ip = {ip: cid for cid, ip, _nama in start_candidates}
                            for res in start_results:
                                if not isinstance(res, tuple):
                                    continue
                                ip, status_str, m3u8_url, got_cookie = res
                                cookies_dirty |= got_cookie
                                if status_str == "auth_expired":
                                    needs_rebootstrap = True
                                    continue
                                last_start_attempt[ip] = started_at
                                if status_str in ("ready", "starting"):
                                    started_count += 1
                                    just_started_ips.add(ip)
                                    warm_hb_ips.add(ip)
                                    warm_live_ips.add(ip)
                                    grace_remaining[ip] = max(grace_polls, 4)
                                    if m3u8_url and m3u8_url not in current_m3u8:
                                        current_m3u8.append(m3u8_url)
                                        session_dirty = True
                                    if store is not None and ip in cid_by_ip:
                                        new_state = "live" if status_str == "ready" else "starting"
                                        new_status = "online" if status_str == "ready" else "standby"
                                        await asyncio.to_thread(
                                            store.set_cctv_health,
                                            cid_by_ip[ip],
                                            {
                                                "status": new_status,
                                                "stream_state": new_state,
                                                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                            },
                                        )
                            if started_count:
                                last_status_poll = -poll_interval

                heartbeat_ips = warm_hb_ips | leased_hb_ips
                hb_check_now = time.monotonic()
                due_ips = (
                    [
                        ip
                        for ip in sorted(heartbeat_ips)
                        if ip in just_started_ips
                        or ip not in _last_heartbeat_at
                        or hb_check_now - _last_heartbeat_at[ip] >= max(0.0, hb_interval - 2.0)
                    ]
                    if not needs_rebootstrap
                    else []
                )
                ok_count = 0
                failed_count = 0
                if due_ips:
                    results = await asyncio.gather(
                        *(
                            _send_single_heartbeat_detailed(
                                client, hb_semaphore, ip, token, csrf, user_agent
                            )
                            for ip in due_ips
                        ),
                        return_exceptions=True,
                    )
                    hb_done_at = time.monotonic()
                    for res in results:
                        if isinstance(res, tuple):
                            ip, ok, auth_expired, got_cookie = res
                            cookies_dirty |= got_cookie
                            if auth_expired:
                                needs_rebootstrap = True
                            if ok:
                                _last_heartbeat_at[ip] = hb_done_at
                                ok_count += 1
                            else:
                                failed_count += 1
                        else:
                            failed_count += 1

                if cookies_dirty:
                    _persist_client_cookies(client, cookies_path, base)
                if session_dirty:
                    updated_session = dict(session)
                    if ip_map:
                        updated_session["ip_map"] = ip_map
                    updated_session["m3u8_urls"] = current_m3u8
                    updated_session["client_token"] = token
                    _persist_session(session_path, updated_session, base)

                cur_counts = (len(warm_hb_ips), len(leased_hb_ips), standby_count, stopped_count)
                if due_ips or started_count or stopped_count or cur_counts != last_counts:
                    log.info(
                        "Depok cycle: started=%d stopped=%d warm=%d leased=%d targeted=%d ok=%d failed=%d standby=%d",
                        started_count,
                        stopped_count,
                        len(warm_hb_ips),
                        len(leased_hb_ips),
                        len(due_ips),
                        ok_count,
                        failed_count,
                        standby_count,
                    )
                    last_counts = cur_counts

            if needs_rebootstrap:
                if do_auto_bootstrap and (
                    last_bootstrap_attempt is None or time.monotonic() - last_bootstrap_attempt >= 60.0
                ):
                    last_bootstrap_attempt = time.monotonic()
                    boot_s, _boot_c = await _bootstrap_session(base, existing_session=session)
                    if boot_s is not None:
                        last_status_poll = -poll_interval
                        await asyncio.sleep(1.0)
                        continue
                else:
                    _mark_auth_expired()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Depok keep-alive cycle failed: %s", exc)

        elapsed = time.monotonic() - cycle_start
        sleep_for = hb_interval - elapsed
        await asyncio.sleep(sleep_for if sleep_for > 0.0 else min(0.1, hb_interval))