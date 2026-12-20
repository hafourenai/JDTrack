"""Replay Dishub Depok CCTV HLS streams using captured session cookies.

Supports:
- Listing all cameras and active streams via GET /cctv/statuses
- Probing a stream playlist (.m3u8)
- Downloading MPEG-TS segments (.ts)
- Recording via ffmpeg while keeping the server stream alive with POST /cctv/heartbeat
"""
from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx

BASE_URL = "https://dishub.depok.go.id"
REFERER_URL = f"{BASE_URL}/cctv"
DEFAULT_DIR = Path(".tmp")
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEARTBEAT_INTERVAL_SEC = 20.0


def load_cookies(cookies_path: Path) -> list[dict[str, Any]]:
    if not cookies_path.exists():
        raise SystemExit(
            f"Cookie file tidak ditemukan: {cookies_path}\n"
            "Jalankan dulu: python scripts/capture_depok_cctv.py"
        )
    return json.loads(cookies_path.read_text(encoding="utf-8"))


def save_cookies_from_client(client: httpx.Client, cookies_path: Path) -> None:
    dumped = [
        {
            "name": c.name,
            "value": c.value,
            "domain": c.domain,
            "path": c.path,
        }
        for c in client.cookies.jar
    ]
    cookies_path.write_text(json.dumps(dumped, indent=2), encoding="utf-8")


def build_client(cookies: list[dict[str, Any]], user_agent: str) -> httpx.Client:
    jar = httpx.Cookies()
    for c in cookies:
        jar.set(
            c["name"],
            c["value"],
            domain=c.get("domain") or "dishub.depok.go.id",
            path=c.get("path") or "/",
        )
    return httpx.Client(
        cookies=jar,
        headers={
            "User-Agent": user_agent,
            "Referer": REFERER_URL,
            "Accept": "*/*",
        },
        timeout=20.0,
        follow_redirects=True,
    )


def ip_to_camera_id(ip: str) -> str:
    return ip.replace(".", "").strip()


def build_depok_registry_entries(cameras: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    provider = {
        "provider_id": "atcs_depok",
        "name": "ATCS Dishub Depok",
        "source_type": "atcs_dishub",
        "cors_policy": "restricted",
        "referer_required": True,
        "tos_note": "Portal CCTV publik Dishub Kota Depok (dishub.depok.go.id/cctv).",
    }
    entries: list[dict[str, Any]] = []
    for c in cameras:
        ip = str(c.get("ip") or "").strip()
        if not ip:
            continue
        try:
            lat = float(str(c.get("latitude", "")).strip())
            lon = float(str(c.get("longitude", "")).strip())
        except ValueError:
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        cam_num = ip_to_camera_id(ip)
        entries.append(
            {
                "camera_id": f"cam-depok-{cam_num}",
                "provider_id": "atcs_depok",
                "name": str(c.get("nama_cctv") or f"Depok {ip}").strip(),
                "corridor": "Kota Depok",
                "zone": "Depok",
                "lon": lon,
                "lat": lat,
                "bearing": None,
                "delivery_mode": "proxy_hls",
                "stream_type": "hls",
                "upstream_stream_url": f"{BASE_URL}/vi/{cam_num}.m3u8",
                "upstream_snapshot_url": None,
                "referer_header": REFERER_URL,
                "poll_ttl_sec": 8,
                "enabled": bool(c.get("status_on", 1)),
            }
        )
    return provider, entries


def merge_depok_into_registry(registry_path: Path, cameras: list[dict[str, Any]]) -> int:
    if registry_path.exists():
        data = json.loads(registry_path.read_text(encoding="utf-8"))
    else:
        data = {"providers": [], "cameras": []}

    provider, depok_cams = build_depok_registry_entries(cameras)
    providers = [p for p in data.get("providers", []) if p.get("provider_id") != "atcs_depok"]
    providers.append(provider)

    existing_cams = [c for c in data.get("cameras", []) if c.get("provider_id") != "atcs_depok"]
    existing_cams.extend(depok_cams)

    data["providers"] = providers
    data["cameras"] = existing_cams
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(depok_cams)


def fetch_statuses(client: httpx.Client) -> dict[str, Any]:
    ts = int(time.time() * 1000)
    resp = client.get(
        f"{BASE_URL}/cctv/statuses?_={ts}",
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    if resp.status_code in (401, 403, 419):
        raise SystemExit("Sesi kedaluwarsa — jalankan ulang scripts/capture_depok_cctv.py.")
    resp.raise_for_status()
    return resp.json()


def send_heartbeat(
    client: httpx.Client,
    ip: str,
    client_token: str,
    csrf_token: str,
    cookies_path: Path,
) -> bool:
    resp = client.post(
        f"{BASE_URL}/cctv/heartbeat",
        data={
            "ip": ip,
            "client_token": client_token,
            "_token": csrf_token,
        },
        headers={
            "Origin": BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    if resp.status_code in (401, 403, 419):
        print(f"[HEARTBEAT] gagal ({resp.status_code}) — sesi/CSRF kedaluwarsa.")
        return False
    resp.raise_for_status()
    if resp.headers.get("set-cookie"):
        save_cookies_from_client(client, cookies_path)
    data = resp.json()
    return bool(data.get("success"))


def start_heartbeat_thread(
    client: httpx.Client,
    ip: str,
    client_token: str,
    csrf_token: str,
    cookies_path: Path,
    stop_event: threading.Event,
) -> threading.Thread:
    def _worker() -> None:
        while not stop_event.is_set():
            try:
                ok = send_heartbeat(client, ip, client_token, csrf_token, cookies_path)
                print(f"[HEARTBEAT] ip={ip} ok={ok}")
                if not ok:
                    break
            except Exception as exc:
                print(f"[HEARTBEAT] error: {exc}")
            stop_event.wait(HEARTBEAT_INTERVAL_SEC)

    t = threading.Thread(target=_worker, name="depok-heartbeat", daemon=True)
    t.start()
    return t


def fetch_m3u8(client: httpx.Client, m3u8_url: str) -> tuple[str, list[str]]:
    sep = "&" if "?" in m3u8_url else "?"
    url = f"{m3u8_url}{sep}_t={int(time.time() * 1000)}"
    resp = client.get(url)
    if resp.status_code in (401, 403):
        raise SystemExit("Sesi kedaluwarsa — jalankan ulang scripts/capture_depok_cctv.py.")
    if resp.status_code == 404:
        raise SystemExit(
            f"Playlist 404 ({m3u8_url}) — stream belum aktif di server. "
            "Jalankan capture_depok_cctv.py dan klik Start Stream pada kamera ini."
        )
    resp.raise_for_status()
    text = resp.text
    if not text.lstrip().startswith("#EXTM3U"):
        raise SystemExit(
            f"Response bukan playlist M3U8 yang valid ({m3u8_url} -> {resp.url}). "
            "Kemungkinan stream kamera ini belum aktif (exists=0) atau sesi kedaluwarsa. "
            "Cek kamera yang LIVE dengan --list, lalu coba --ip <ip_live>."
        )
    segments = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.startswith("#")
    ]
    return text, segments


def download_segments(
    client: httpx.Client,
    m3u8_url: str,
    out_dir: Path,
    max_segments: int,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    _, segments = fetch_m3u8(client, m3u8_url)
    base = m3u8_url.rsplit("/", 1)[0] + "/"
    seen: set[str] = set()

    while len(seen) < max_segments:
        for seg in segments:
            if len(seen) >= max_segments:
                break
            if seg in seen:
                continue
            seg_url = seg if seg.startswith("http") else base + seg
            r = client.get(seg_url)
            r.raise_for_status()
            target = out_dir / Path(seg_url.split("?", 1)[0]).name
            target.write_bytes(r.content)
            seen.add(seg)
            print(f"[TS] {target.name} ({len(r.content)} bytes)")
        if len(seen) < max_segments:
            time.sleep(2.0)
            _, segments = fetch_m3u8(client, m3u8_url)


def record_ffmpeg(
    client: httpx.Client,
    m3u8_url: str,
    out_file: Path,
    duration: int,
    user_agent: str,
) -> int:
    out_file.parent.mkdir(parents=True, exist_ok=True)
    cookie_header = "; ".join(f"{c.name}={c.value}" for c in client.cookies.jar)
    headers = (
        f"Cookie: {cookie_header}\r\n"
        f"Referer: {REFERER_URL}\r\n"
        f"User-Agent: {user_agent}\r\n"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-headers",
        headers,
        "-i",
        f"{m3u8_url}?_t={int(time.time() * 1000)}",
        "-c",
        "copy",
        "-t",
        str(duration),
        str(out_file),
    ]
    proc = subprocess.run(cmd)
    return proc.returncode


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay Dishub Depok CCTV streams.")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_DIR, help="Directory containing captured cookies/session.")
    parser.add_argument("--list", action="store_true", help="List all cameras from /cctv/statuses.")
    parser.add_argument("--export-json", type=Path, default=None, help="Optional path to save /cctv/statuses JSON.")
    parser.add_argument(
        "--export-registry",
        type=Path,
        default=None,
        help="Merge Depok cameras from /cctv/statuses into a CCTV registry JSON file (e.g. data/cctv_registry.json).",
    )
    parser.add_argument("--ip", default=None, help="Target camera IP (e.g. 10.10.90.35). Defaults to captured IP.")
    parser.add_argument("--mode", choices=["probe", "segments", "ffmpeg"], default="probe", help="Replay action.")
    parser.add_argument("--max-segments", type=int, default=10, help="Max .ts segments for --mode segments.")
    parser.add_argument("--duration", type=int, default=60, help="Recording duration (seconds) for --mode ffmpeg.")
    parser.add_argument("--out", type=Path, default=None, help="Output dir (segments) or file (ffmpeg).")
    parser.add_argument("--no-heartbeat", action="store_true", help="Disable background POST /cctv/heartbeat.")
    args = parser.parse_args()

    cookies_path = args.state_dir / "depok_cookies.json"
    session_path = args.state_dir / "depok_session.json"

    cookies = load_cookies(cookies_path)
    session_data: dict[str, Any] = {}
    if session_path.exists():
        session_data = json.loads(session_path.read_text(encoding="utf-8"))

    user_agent = session_data.get("user_agent") or DEFAULT_UA
    client = build_client(cookies, user_agent)

    try:
        if args.list or args.export_registry:
            statuses = fetch_statuses(client)
            cameras = statuses.get("cameras", [])
            if args.list:
                active = [c for c in cameras if c.get("exists") == 1]
                print(f"Updated at: {statuses.get('updated_at')} | Total: {len(cameras)} | Active (exists=1): {len(active)}")
                for c in cameras:
                    flag = "LIVE" if c.get("exists") == 1 else ("ON  " if c.get("status_on") == 1 else "OFF ")
                    cam_id = ip_to_camera_id(c["ip"])
                    print(f"[{flag}] {c['ip']:13s} (id={cam_id}) - {c['nama_cctv']}")
            if args.export_json:
                args.export_json.parent.mkdir(parents=True, exist_ok=True)
                args.export_json.write_text(json.dumps(statuses, indent=2), encoding="utf-8")
                print("Exported:", args.export_json)
            if args.export_registry:
                count = merge_depok_into_registry(args.export_registry, cameras)
                print(f"Merged {count} Depok cameras into {args.export_registry}")
            return

        ip = args.ip or session_data.get("ip")
        if ip:
            m3u8_url = f"{BASE_URL}/vi/{ip_to_camera_id(ip)}.m3u8"
        elif session_data.get("m3u8_urls"):
            m3u8_url = session_data["m3u8_urls"][-1]
        else:
            raise SystemExit("Tidak ada --ip atau m3u8_urls tersimpan. Jalankan capture_depok_cctv.py atau beri --ip.")

        stop_event = threading.Event()
        hb_thread: threading.Thread | None = None
        client_token = session_data.get("client_token")
        csrf_token = session_data.get("_token")

        if not args.no_heartbeat and ip and client_token and csrf_token:
            hb_thread = start_heartbeat_thread(client, ip, client_token, csrf_token, cookies_path, stop_event)
        elif not args.no_heartbeat:
            print("[INFO] Heartbeat dilewati (ip/client_token/_token tidak lengkap di depok_session.json).")

        try:
            print("M3U8:", m3u8_url)
            if args.mode == "probe":
                playlist, segments = fetch_m3u8(client, m3u8_url)
                print(playlist.strip())
                print(f"Total segments in playlist: {len(segments)}")
            elif args.mode == "segments":
                out_dir = args.out or (args.state_dir / "depok_ts")
                download_segments(client, m3u8_url, out_dir, args.max_segments)
            elif args.mode == "ffmpeg":
                out_file = args.out or (args.state_dir / f"depok_{ip_to_camera_id(ip or 'stream')}.ts")
                rc = record_ffmpeg(client, m3u8_url, out_file, args.duration, user_agent)
                if rc != 0:
                    raise SystemExit(f"ffmpeg exited with code {rc}")
        finally:
            stop_event.set()
            if hb_thread is not None:
                hb_thread.join(timeout=2.0)
    finally:
        client.close()


if __name__ == "__main__":
    main()
