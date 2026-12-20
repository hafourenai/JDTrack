"""CLI live probe & importer for public Jabodetabek CCTV candidates."""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.cctv_security import SsrfBlockedError, validate_upstream_url

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HLS_CONTENT_TYPES = {
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "audio/mpegurl",
    "audio/x-mpegurl",
}
IMAGE_CONTENT_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
PROBE_READ_BYTES = 8192
URL_RE = re.compile(r"https?://[^\s|`'\")>]+")


def detect_stream_type(url: str, content_type: str, sample_bytes: bytes) -> str | None:
    ct = content_type.split(";", 1)[0].strip().lower()
    if ct in HLS_CONTENT_TYPES:
        return "hls"
    if ct in IMAGE_CONTENT_TYPES:
        return "snapshot"
    head = sample_bytes[:256].lstrip()
    if head.startswith(b"#EXTM3U"):
        return "hls"
    path_lower = urlsplit(url).path.lower()
    if path_lower.endswith(".m3u8") and ct.startswith("text/"):
        return "hls"
    if any(path_lower.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")) and ct.startswith("image/"):
        return "snapshot"
    return None


def classify_delivery_mode(
    url: str,
    stream_type: str,
    acao: str | None,
    referer_header: str | None,
) -> str:
    is_https = urlsplit(url).scheme.lower() == "https"
    cors_open = (acao or "").strip() == "*"
    if is_https and cors_open and not referer_header:
        return "direct"
    return "proxy_hls" if stream_type == "hls" else "proxy_snapshot"


def probe_candidate(
    cand: dict[str, Any],
    *,
    client: httpx.Client | None = None,
    resolve_dns: bool = True,
    timeout_sec: float = 5.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    camera_id = str(cand["camera_id"])
    operator = str(cand.get("provider_id") or "unknown")
    url = str(
        cand.get("url")
        or cand.get("upstream_stream_url")
        or cand.get("upstream_snapshot_url")
        or ""
    ).strip()
    referer = cand.get("referer_header") or None

    base_entry: dict[str, Any] = {
        "camera_id": camera_id,
        "provider_id": operator,
        "name": cand.get("name", camera_id),
        "corridor": cand.get("corridor", ""),
        "zone": cand.get("zone", "Jabodetabek"),
        "lon": float(cand["lon"]),
        "lat": float(cand["lat"]),
        "bearing": cand.get("bearing"),
        "delivery_mode": cand.get("delivery_mode", "proxy_snapshot"),
        "stream_type": cand.get("stream_type", "snapshot"),
        "upstream_stream_url": None,
        "upstream_snapshot_url": None,
        "referer_header": referer,
        "poll_ttl_sec": int(cand.get("poll_ttl_sec", 8)),
        "enabled": False,
    }

    if not url:
        return base_entry, {
            "camera_id": camera_id,
            "operator": operator,
            "stream_type": "-",
            "delivery_mode": "-",
            "latency_ms": None,
            "status": "error: missing URL",
        }

    try:
        validate_upstream_url(url, resolve_dns=resolve_dns)
    except SsrfBlockedError as exc:
        return base_entry, {
            "camera_id": camera_id,
            "operator": operator,
            "stream_type": "-",
            "delivery_mode": "-",
            "latency_ms": None,
            "status": f"blocked: {exc}",
        }

    headers = {"User-Agent": BROWSER_USER_AGENT}
    if referer:
        headers["Referer"] = str(referer)

    own_client = client is None
    active_client = client or httpx.Client(timeout=timeout_sec, follow_redirects=False)
    t0 = time.monotonic()
    try:
        with active_client.stream("GET", url, headers=headers) as resp:
            latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
            if resp.status_code >= 400 or 300 <= resp.status_code < 400:
                return base_entry, {
                    "camera_id": camera_id,
                    "operator": operator,
                    "stream_type": "-",
                    "delivery_mode": "-",
                    "latency_ms": latency_ms,
                    "status": f"error: HTTP {resp.status_code}",
                }
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total >= PROBE_READ_BYTES:
                    break
            sample = b"".join(chunks)[:PROBE_READ_BYTES]
            ct = resp.headers.get("content-type", "")
            acao = resp.headers.get("access-control-allow-origin")
    except httpx.HTTPError as exc:
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
        return base_entry, {
            "camera_id": camera_id,
            "operator": operator,
            "stream_type": "-",
            "delivery_mode": "-",
            "latency_ms": latency_ms,
            "status": f"error: {type(exc).__name__}",
        }
    finally:
        if own_client:
            active_client.close()

    stream_type = detect_stream_type(url, ct, sample)
    if stream_type is None:
        return base_entry, {
            "camera_id": camera_id,
            "operator": operator,
            "stream_type": "-",
            "delivery_mode": "-",
            "latency_ms": latency_ms,
            "status": f"error: unsupported content-type ({ct or 'unknown'})",
        }

    delivery_mode = classify_delivery_mode(url, stream_type, acao, referer)
    base_entry["stream_type"] = stream_type
    base_entry["delivery_mode"] = delivery_mode
    base_entry["enabled"] = True
    if stream_type == "hls":
        base_entry["upstream_stream_url"] = url
        base_entry["upstream_snapshot_url"] = cand.get("upstream_snapshot_url")
    else:
        base_entry["upstream_snapshot_url"] = url

    return base_entry, {
        "camera_id": camera_id,
        "operator": operator,
        "stream_type": stream_type,
        "delivery_mode": delivery_mode,
        "latency_ms": latency_ms,
        "status": "online",
    }


def parse_markdown_doc(doc_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract candidate URLs from a markdown registry doc (tables or JSON blocks)."""
    text = doc_path.read_text(encoding="utf-8")
    cameras: list[dict[str, Any]] = []
    idx = 0
    for line in text.splitlines():
        if not line.strip().startswith("|") or "---" in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        url_match = URL_RE.search(line)
        if not url_match:
            continue
        idx += 1
        cameras.append(
            {
                "camera_id": f"doc-cam-{idx:03d}",
                "provider_id": cells[0].lower().replace(" ", "_") or "public_doc",
                "name": cells[1] or f"Camera {idx}",
                "corridor": cells[2] if len(cells) > 2 else "",
                "zone": "Jabodetabek",
                "lon": 106.827,
                "lat": -6.192,
                "url": url_match.group(0),
            }
        )
    return [], cameras


def format_summary_table(rows: list[dict[str, Any]]) -> str:
    cols = ["camera_id", "operator", "stream_type", "delivery_mode", "latency_ms", "status"]
    widths = {c: len(c) for c in cols}
    str_rows = []
    for r in rows:
        sr = {c: ("-" if r.get(c) is None else str(r.get(c))) for c in cols}
        for c in cols:
            widths[c] = max(widths[c], len(sr[c]))
        str_rows.append(sr)
    header = " | ".join(c.ljust(widths[c]) for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for sr in str_rows:
        lines.append(" | ".join(sr[c].ljust(widths[c]) for c in cols))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Probe public CCTV candidates and write cctv_registry.json")
    parser.add_argument("--input", type=Path, default=None, help="Candidate JSON file")
    parser.add_argument("--parse-doc", type=Path, default=None, help="Optional markdown doc with CCTV URLs")
    parser.add_argument("--output", type=Path, default=Path("data/cctv_registry.json"))
    parser.add_argument("--only-working", action="store_true", help="Exclude failed/offline cameras from output")
    args = parser.parse_args()

    providers: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    if args.input and args.input.is_file():
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        providers.extend(payload.get("providers", []))
        candidates.extend(payload.get("cameras", []))
    if args.parse_doc and args.parse_doc.is_file():
        doc_provs, doc_cams = parse_markdown_doc(args.parse_doc)
        providers.extend(doc_provs)
        candidates.extend(doc_cams)

    if not candidates:
        raise SystemExit("No CCTV candidates found. Provide --input or --parse-doc.")

    out_cameras: list[dict[str, Any]] = []
    summary_rows: list[dict[str, Any]] = []
    with httpx.Client(timeout=5.0, follow_redirects=False) as client:
        for cand in candidates:
            entry, summary = probe_candidate(cand, client=client, resolve_dns=True)
            summary_rows.append(summary)
            if not args.only_working or entry["enabled"]:
                out_cameras.append(entry)

    out_payload = {"providers": providers, "cameras": out_cameras}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(format_summary_table(summary_rows))
    print(f"\nWrote {len(out_cameras)} cameras to {args.output}")


if __name__ == "__main__":
    main()
