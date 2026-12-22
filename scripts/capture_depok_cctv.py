"""Manual reCAPTCHA capture helper for dishub.depok.go.id CCTV streams.

Launches a visible Chromium browser via Playwright so the user can solve the
reCAPTCHA gate once and start camera streams, then merges and atomically saves
cookies, CSRF token, client_token, ip_map, and observed .m3u8 URLs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

DEFAULT_DIR = Path(".tmp")
CCTV_URL = "https://dishub.depok.go.id/cctv"
AWS_SCP_TARGET = "ubuntu@16.179.19.150:~/JDTrack/.tmp/"


def _read_json_safe(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically via a temporary sibling file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def merge_cookies(
    existing: list[dict[str, Any]], incoming: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Merge Playwright cookies by (name, domain, path) without dropping prior cookies."""
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for source in (existing, incoming):
        if not isinstance(source, list):
            continue
        for c in source:
            if not isinstance(c, dict) or not c.get("name"):
                continue
            key = (
                str(c["name"]),
                str(c.get("domain") or "dishub.depok.go.id"),
                str(c.get("path") or "/"),
            )
            merged[key] = dict(c)
    return list(merged.values())


def merge_session_data(
    existing: dict[str, Any], updates: dict[str, Any]
) -> dict[str, Any]:
    """Merge session metadata so prior m3u8_urls, ip_map, and tokens are preserved."""
    base = dict(existing) if isinstance(existing, dict) else {}
    seen_urls: list[str] = []
    for url in list(base.get("m3u8_urls") or []) + list(updates.get("m3u8_urls") or []):
        if isinstance(url, str) and url and url not in seen_urls:
            seen_urls.append(url)

    merged_ip_map: dict[str, str] = {}
    if isinstance(base.get("ip_map"), dict):
        merged_ip_map.update({str(k): str(v) for k, v in base["ip_map"].items() if k and v})
    if isinstance(updates.get("ip_map"), dict):
        merged_ip_map.update({str(k): str(v) for k, v in updates["ip_map"].items() if k and v})

    result: dict[str, Any] = {
        "m3u8_urls": seen_urls,
        "ip": updates.get("ip") or base.get("ip"),
        "client_token": updates.get("client_token") or base.get("client_token"),
        "_token": updates.get("_token") or base.get("_token"),
        "user_agent": updates.get("user_agent") or base.get("user_agent"),
        "ip_map": merged_ip_map,
    }
    return result


def _load_featured_depok_cameras(registry_path: Path | None) -> dict[str, str]:
    """Return {camera_num: camera_name} for featured Depok cameras."""
    if registry_path is None or not registry_path.is_file():
        return {}
    from backend.cctv_registry import load_registry_file

    registry = load_registry_file(registry_path)
    return {
        cam.camera_id.removeprefix("cam-depok-"): cam.name
        for cam in registry.cameras.values()
        if cam.provider_id == "atcs_depok" and cam.enabled and cam.featured
    }


def _classify_status(record: dict[str, Any]) -> str:
    if not record:
        return "UNKNOWN"
    if int(record.get("status_on", 0) or 0) != 1:
        return "OFF"
    if int(record.get("exists", 0) or 0) == 1:
        return "LIVE"
    return "STANDBY"


async def capture(
    out_dir: Path,
    cctv_url: str,
    *,
    registry_path: Path | None = None,
    only_featured: bool = False,
) -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise SystemExit(
            "Playwright belum terpasang. Install dengan:\n"
            "  pip install playwright && playwright install chromium"
        ) from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / "depok_state.json"
    cookies_path = out_dir / "depok_cookies.json"
    session_path = out_dir / "depok_session.json"

    featured_names = _load_featured_depok_cameras(registry_path) if only_featured else {}
    curated_ids = set(featured_names)

    m3u8_urls: list[str] = []
    heartbeat_params: dict[str, str] = {}
    camera_ips: dict[str, str] = {}
    latest_records: dict[str, dict[str, Any]] = {}
    live_nums_seen: set[str] = set()
    save_lock = asyncio.Lock()
    initial_printed = False

    async def persist_incremental(page: Any, ctx: Any, reason: str) -> None:
        async with save_lock:
            try:
                csrf_token = await page.evaluate(
                    """() => {
                        const meta = document.querySelector('meta[name="csrf-token"]');
                        if (meta && meta.content) return meta.content;
                        const inp = document.querySelector('input[name="_token"]');
                        return inp ? inp.value : null;
                    }"""
                )
                user_agent = await page.evaluate("() => navigator.userAgent")
            except Exception:
                csrf_token = None
                user_agent = None

            if "_token" not in heartbeat_params and csrf_token:
                heartbeat_params["_token"] = csrf_token

            try:
                raw_cookies = await ctx.cookies()
            except Exception:
                raw_cookies = []
            existing_cookies = _read_json_safe(cookies_path, [])
            merged_cookies = merge_cookies(existing_cookies, raw_cookies)
            atomic_write_json(cookies_path, merged_cookies)

            existing_session = _read_json_safe(session_path, {})
            merged_session = merge_session_data(
                existing_session,
                {
                    "m3u8_urls": m3u8_urls,
                    "ip": heartbeat_params.get("ip"),
                    "client_token": heartbeat_params.get("client_token"),
                    "_token": heartbeat_params.get("_token"),
                    "user_agent": user_agent,
                    "ip_map": camera_ips,
                },
            )
            atomic_write_json(session_path, merged_session)

            try:
                tmp_state = state_path.with_name(f".{state_path.name}.tmp")
                await ctx.storage_state(path=str(tmp_state))
                os.replace(tmp_state, state_path)
            except Exception:
                pass
            print(f"[SAVED:{reason}] cookies={len(merged_cookies)}, m3u8={len(merged_session['m3u8_urls'])}, ip_map={len(merged_session['ip_map'])}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        ctx = await browser.new_context(
            storage_state=str(state_path) if state_path.exists() else None,
            locale="id-ID",
        )
        page = await ctx.new_page()

        def on_request(req: Any) -> None:
            if "/cctv/" in req.url and req.method == "POST":
                body = req.post_data or ""
                parsed = parse_qs(body)
                for key in ("ip", "client_token", "_token"):
                    if key in parsed and parsed[key]:
                        heartbeat_params[key] = parsed[key][0]
                if "ip" in parsed:
                    action = req.url.split("/")[-1]
                    ip_val = parsed["ip"][0]
                    print("[POST]", action, {"ip": ip_val, "client_token": heartbeat_params.get("client_token")})
                    if action in ("start-stream", "heartbeat"):
                        cam_num = ip_val.replace(".", "")
                        camera_ips[cam_num] = ip_val
                        if cam_num not in live_nums_seen:
                            live_nums_seen.add(cam_num)
                            asyncio.create_task(persist_incremental(page, ctx, f"live-{cam_num}"))

        async def on_response(resp: Any) -> None:
            nonlocal initial_printed
            if "/cctv/statuses" in resp.url and resp.status == 200:
                try:
                    payload = await resp.json()
                except Exception:
                    return
                if not isinstance(payload, dict):
                    return
                cameras = payload.get("cameras") or []
                for cam in cameras:
                    if isinstance(cam, dict) and cam.get("ip"):
                        cam_num = str(cam["ip"]).replace(".", "")
                        camera_ips[cam_num] = str(cam["ip"])
                        latest_records[cam_num] = cam
                        if _classify_status(cam) == "LIVE" and (not only_featured or cam_num in curated_ids):
                            if cam_num not in live_nums_seen:
                                live_nums_seen.add(cam_num)
                                if initial_printed:
                                    await persist_incremental(page, ctx, f"status-live-{cam_num}")

                if only_featured and not initial_printed:
                    initial_printed = True
                    print("\n=== Daftar 14 Kamera Depok Terkurasi (Status Awal) ===")
                    standby_names: list[str] = []
                    for cam_num in sorted(curated_ids):
                        rec = latest_records.get(cam_num, {})
                        st = _classify_status(rec)
                        name = featured_names.get(cam_num, rec.get("nama_cctv") or f"cam-depok-{cam_num}")
                        print(f"  [{st:<7}] cam-depok-{cam_num} | {name}")
                        if st == "STANDBY":
                            standby_names.append(f"{name} (cam-depok-{cam_num})")
                    if standby_names:
                        print("\nTitik yang masih STANDBY (silakan klik Start Stream di browser untuk membangunkan):")
                        for item in standby_names:
                            print(f"  - {item}")
                    else:
                        print("\nSemua kamera terkurasi sudah LIVE!")
                    print("=====================================================\n")

            if ".m3u8" in resp.url and "dishub.depok.go.id" in resp.url and resp.status == 200:
                ct = (resp.headers.get("content-type") or "").lower()
                if "mpegurl" in ct or "text/plain" in ct:
                    base_url = resp.url.split("?", 1)[0]
                    is_new = base_url not in m3u8_urls
                    if is_new:
                        m3u8_urls.append(base_url)
                        print("[M3U8]", resp.url)
                        cam_num = Path(base_url).stem
                        live_nums_seen.add(cam_num)
                        await persist_incremental(page, ctx, f"m3u8-{cam_num}")

        page.on("request", on_request)
        page.on("response", on_response)

        if only_featured and featured_names:
            print(f"Mode --only-featured aktif ({len(featured_names)} kamera Depok terkurasi).")
        await page.goto(cctv_url, wait_until="domcontentloaded")
        print("1) Selesaikan reCAPTCHA di browser.")
        print("2) Klik Start Stream pada kamera yang masih STANDBY.")
        try:
            await asyncio.to_thread(input, "3) Tekan Enter setelah selesai (atau tutup terminal/browser)...\n")
        except (EOFError, KeyboardInterrupt):
            pass

        if not page.is_closed():
            await page.wait_for_timeout(1000)
            await persist_incremental(page, ctx, "final")

        print("\n=== Ringkasan Sesi Dishub Depok ===")
        print(" -", cookies_path)
        print(" -", session_path)
        print(" -", state_path)
        if only_featured and curated_ids:
            live_list: list[str] = []
            standby_list: list[str] = []
            for cam_num in sorted(curated_ids):
                name = featured_names.get(cam_num, f"cam-depok-{cam_num}")
                st = _classify_status(latest_records.get(cam_num, {}))
                if cam_num in live_nums_seen or st == "LIVE":
                    live_list.append(f"cam-depok-{cam_num} ({name})")
                else:
                    standby_list.append(f"cam-depok-{cam_num} ({name}) [{st}]")
            print(f"LIVE ({len(live_list)}): {', '.join(live_list) if live_list else '-'}")
            print(f"STANDBY/LAINNYA ({len(standby_list)}): {', '.join(standby_list) if standby_list else '-'}")
        print("\nUpload ke AWS staging dengan 1 baris:")
        print(f"scp {cookies_path} {session_path} {state_path} {AWS_SCP_TARGET}")
        await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture Dishub Depok CCTV session after manual reCAPTCHA.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_DIR, help="Directory for saved cookies/session.")
    parser.add_argument("--url", default=CCTV_URL, help="Target CCTV page URL.")
    parser.add_argument("--only-featured", action="store_true", help="Show and focus on featured registry cameras.")
    parser.add_argument("--registry", type=Path, default=Path("data/cctv_registry.json"), help="CCTV registry JSON path.")
    args = parser.parse_args()
    asyncio.run(capture(args.out_dir, args.url, registry_path=args.registry, only_featured=args.only_featured))


if __name__ == "__main__":
    main()
