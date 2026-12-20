"""Manual reCAPTCHA capture helper for dishub.depok.go.id CCTV streams.

Launches a visible Chromium browser via Playwright so the user can solve the
reCAPTCHA gate once and start a camera stream, then saves cookies, CSRF token,
client_token, and observed .m3u8 URLs for headless replay.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

DEFAULT_DIR = Path(".tmp")
CCTV_URL = "https://dishub.depok.go.id/cctv"


async def capture(out_dir: Path, cctv_url: str) -> None:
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

    m3u8_urls: list[str] = []
    heartbeat_params: dict[str, str] = {}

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
                    print("[POST]", req.url.split("/")[-1], {k: heartbeat_params.get(k) for k in ("ip", "client_token")})

        def on_response(resp: Any) -> None:
            if ".m3u8" in resp.url and "dishub.depok.go.id" in resp.url and resp.status == 200:
                ct = (resp.headers.get("content-type") or "").lower()
                if "mpegurl" in ct or "text/plain" in ct:
                    base_url = resp.url.split("?", 1)[0]
                    if base_url not in m3u8_urls:
                        m3u8_urls.append(base_url)
                    print("[M3U8]", resp.url)

        page.on("request", on_request)
        page.on("response", on_response)

        await page.goto(cctv_url, wait_until="domcontentloaded")
        print("1) Selesaikan reCAPTCHA di browser.")
        print("2) Klik Start Stream pada kamera yang diinginkan.")
        await asyncio.to_thread(input, "3) Tekan Enter setelah video mulai jalan...")

        await page.wait_for_timeout(2000)

        # Fallback: grab CSRF _token and User-Agent from page DOM if heartbeat was not captured yet.
        csrf_token = await page.evaluate(
            """() => {
                const meta = document.querySelector('meta[name="csrf-token"]');
                if (meta && meta.content) return meta.content;
                const inp = document.querySelector('input[name="_token"]');
                return inp ? inp.value : null;
            }"""
        )
        user_agent = await page.evaluate("() => navigator.userAgent")

        if "_token" not in heartbeat_params and csrf_token:
            heartbeat_params["_token"] = csrf_token

        await ctx.storage_state(path=str(state_path))
        cookies = await ctx.cookies()

        cookies_path.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
        session_data = {
            "m3u8_urls": m3u8_urls,
            "ip": heartbeat_params.get("ip"),
            "client_token": heartbeat_params.get("client_token"),
            "_token": heartbeat_params.get("_token"),
            "user_agent": user_agent,
        }
        session_path.write_text(json.dumps(session_data, indent=2), encoding="utf-8")

        print("Tersimpan:")
        print(" -", cookies_path)
        print(" -", session_path)
        print(" - total m3u8:", len(m3u8_urls))
        await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture Dishub Depok CCTV session after manual reCAPTCHA.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_DIR, help="Directory for saved cookies/session.")
    parser.add_argument("--url", default=CCTV_URL, help="Target CCTV page URL.")
    args = parser.parse_args()
    asyncio.run(capture(args.out_dir, args.url))


if __name__ == "__main__":
    main()
