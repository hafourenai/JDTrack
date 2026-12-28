"""Review verified DJKA candidates. Offline unless --live, never writes a database."""
import argparse
import csv
import json
import math
import os
import ssl
from backend.api.osint import PublicConnection
from urllib.parse import urlsplit
import time
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx

from backend.cctv_djka import (
    MAX_MANIFEST_BYTES, PROVIDER, TYPES, allowed_hosts, provider_tag, validate_candidate, SLUG, display_host, inspect_playlist, parse_url, stream_url,
)
from backend.cctv_registry import CctvCameraSpec, CctvProvider
from backend.cctv_security import validate_upstream_url

AGENT = "JDTrack-DJKA-PlaylistProbe/1.0"
ROBOTS = "https://trafik.live/robots.txt"
PROVIDER_ROW = CctvProvider(provider_id=PROVIDER, name="trafik.live (DJKA)", source_type="other")


def read_rows(path: Path) -> list:
    with path.open(encoding="utf-8-sig", newline="") as src:
        if path.suffix.lower() == ".csv":
            return list(csv.DictReader(src))
        return json.load(src)


def coordinate(value, limit):
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not -limit <= float(value) <= limit:
        raise ValueError("Invalid coordinate")
    return float(value)


def metadata(row, key):
    value = row.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or not value.isprintable() or "\\" in value:
        raise ValueError("Invalid metadata")
    return value.strip()


def manifest(rows: list, *, hosts=None, provider=PROVIDER) -> dict:
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected nonempty array")
    provider_tag(provider)
    if hosts is not None:
        hosts = sorted(allowed_hosts(hosts))
        if not hosts:
            raise ValueError("No allowed hosts")
    cameras, review, seen = [], [], set()
    for row in rows:
        if isinstance(row, str):
            row = {"url" if "/" in row else "slug": row}
        if not isinstance(row, dict):
            raise ValueError("Invalid candidate")
        url = row.get("url") or stream_url(row.get("slug"))
        if hosts is None:
            slug = parse_url(url)
        else:
            parts = validate_candidate(url, hosts)
            slug = row.get("slug") or parts.path.rsplit("/", 1)[-1][:-5]
            if not SLUG.fullmatch(slug) or len(slug) > 100:
                raise ValueError("Provide a clean camera slug")
        if slug in seen or (row.get("slug") and row["slug"] != slug):
            raise ValueError("Duplicate or inconsistent candidate")
        seen.add(slug)
        lat, lon = coordinate(row.get("lat"), 90), coordinate(row.get("lon"), 180)
        flag = str(row.get("featured", "")).strip().lower()
        if flag not in ("", "false", "0", "true", "1"):
            raise ValueError("Invalid featured value")
        fields = dict(
            camera_id=f"cam-{'djka' if provider == PROVIDER else provider}-{slug}", provider_id=provider, name=metadata(row, "name"),
            corridor=metadata(row, "corridor"), zone=metadata(row, "zone"), lat=lat, lon=lon,
            delivery_mode="proxy_hls", stream_type="hls", upstream_stream_url=url,
            enabled=False, featured=flag in ("true", "1"),
        )
        missing = lat is None or lon is None
        review.append(dict(**fields, needs_coordinates=missing, needs_name=not fields["name"],
                           location=metadata(row, "location"), coordinate_source=metadata(row, "coordinate_source"),
                           status="unchecked"))
        if not missing and fields["name"]:
            cameras.append(CctvCameraSpec(**fields).model_dump())
    source = PROVIDER_ROW if provider == PROVIDER else CctvProvider(provider_id=provider, name=provider, source_type="other")
    result = {"providers": [source.model_dump()], "cameras": cameras, "_review": review}
    if hosts is not None:
        result["_allowed_hosts"] = hosts
    return result


def sql_export(data: dict) -> str:
    """Insert only complete, disabled candidates. Never change an existing row."""
    if not data["cameras"]:
        return "-- No candidates with both coordinates and a verified name.\n"

    def literal(value):
        return "'" + value.replace("'", "''") + "'"

    source = CctvProvider.model_validate(data["providers"][0])
    lines = [
        "BEGIN;", "SET LOCAL standard_conforming_strings = on;",
        "INSERT INTO cctv_providers (provider_id, name, source_type)",
        f"VALUES ({literal(source.provider_id)}, {literal(source.name)}, 'other') ON CONFLICT (provider_id) DO NOTHING;",
    ]
    for row in data["cameras"]:
        cam = CctvCameraSpec.model_validate(row)
        values = ", ".join(map(literal, [cam.camera_id, source.provider_id, cam.name, cam.corridor, cam.zone]))
        lines.extend([
            "INSERT INTO cctv_cameras (camera_id, provider_id, name, corridor, zone, geom,",
            "  delivery_mode, stream_type, upstream_stream_url, poll_ttl_sec, enabled, featured)",
            f"VALUES ({values}, ST_SetSRID(ST_MakePoint({cam.lon}, {cam.lat}), 4326),",
            f"  'proxy_hls', 'hls', {literal(cam.upstream_stream_url)}, 8, FALSE, {str(cam.featured).upper()})",
            "ON CONFLICT (camera_id) DO NOTHING;",
        ])
    return "\n".join([*lines, "COMMIT;", ""])


def limited_body(resp: httpx.Response) -> bytes:
    if resp.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("Compressed responses unsupported")
    body = bytearray()
    for chunk in resp.iter_bytes(chunk_size=16384):
        if len(body) + len(chunk) > MAX_MANIFEST_BYTES:
            raise ValueError("Response too large")
        body.extend(chunk)
    return bytes(body)


def probe(data, client, *, delay=2.0, timeout=5.0, robots=False, head=False):
    """Serial by design. All requests, including optional HEADs, share the delay."""
    hosts = data.get("_allowed_hosts")
    requested = False

    def request(url, method="GET"):
        nonlocal requested
        if requested:
            time.sleep(delay)
        requested = True
        if hosts is not None and urlsplit(url).netloc not in allowed_hosts(hosts):
            raise ValueError("Unlisted request")
        validate_upstream_url(url, resolve_dns=True)
        client.cookies.clear()
        return client.stream(method, url, follow_redirects=False, timeout=timeout,
                             headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})

    policy = None
    if robots and len({urlsplit(i["upstream_stream_url"]).netloc for i in data["_review"]}) > 1:
        raise ValueError("Use one origin per robots batch")
    if robots:
        try:
            with request(("https://" + urlsplit(data["_review"][0]["upstream_stream_url"]).netloc + "/robots.txt") if hosts else ROBOTS) as resp:
                data["_robots_http"] = resp.status_code
                if resp.status_code == 200:
                    policy = RobotFileParser()
                    policy.parse(limited_body(resp).decode("utf-8").splitlines())
                    delay = max(delay, policy.crawl_delay(AGENT) or 0)
                elif resp.status_code != 404:
                    data["_stop"] = "robots unavailable or blocked"
                    return
        except (ValueError, httpx.HTTPError):
            data["_stop"] = "robots check failed"
            return

    for item in data["_review"]:
        url = item["upstream_stream_url"]
        validate_candidate(url, hosts) if hosts is not None else parse_url(url)
        if policy and not policy.can_fetch(AGENT, url):
            item["reason"] = "robots disallow"
            continue
        item["status"] = "degraded"
        try:
            with request(url) as resp:
                code = item["http"] = resp.status_code
                mime = resp.headers.get("content-type", "").partition(";")[0].strip().lower()
                item["content_type"] = mime if mime in TYPES | {"text/html", "text/plain", "application/json",
                                                                "application/octet-stream"} else "other"
                if code in (401, 403, 429):
                    data["_stop"] = "access restricted or rate limited; no retries"
                    item["reason"] = data["_stop"]
                    break
                if resp.is_redirect:
                    item["redirect_host"] = display_host(resp.headers.get("location", ""))
                    item["reason"] = "redirect refused"
                    continue
                if code != 200:
                    item["reason"] = "unexpected HTTP status"
                    continue
                if mime not in TYPES:
                    item["reason"] = "unexpected content type"
                    continue
                info, first = inspect_playlist(url, limited_body(resp), mime, hosts=hosts)
                item.update(info)
            if not info["proxy_compatible"]:
                item["reason"] = "references outside supported proxy paths"
                continue
            if head and first and (not policy or policy.can_fetch(AGENT, first)):
                with request(first, "HEAD") as resp:
                    item["head_http"] = resp.status_code
                    if resp.status_code in (401, 403, 429):
                        data["_stop"] = "segment HEAD blocked; no retries"
                        break
                    if not resp.is_success:
                        item["reason"] = "segment HEAD inconclusive"
                        continue
            item["status"] = "standby"
        except (ValueError, httpx.HTTPError, httpx.InvalidURL):
            item["reason"] = "blocked address, transport error or invalid playlist"


class PinnedStream(httpx.SyncByteStream):
    def __init__(self, connection, response):
        self.connection, self.response = connection, response

    def __iter__(self):
        while chunk := self.response.read1(16384):
            yield chunk

    def close(self):
        self.connection.close()


class PinnedTransport(httpx.BaseTransport):
    def handle_request(self, request):
        host = request.url.host
        validate_upstream_url(str(request.url), resolve_dns=True)
        connection = PublicConnection(host, timeout=5, context=ssl.create_default_context())
        try:
            connection.request(request.method, request.url.raw_path.decode("ascii"),
                               headers=dict(request.headers))
            response = connection.getresponse()
            return httpx.Response(response.status, headers=response.getheaders(),
                                  stream=PinnedStream(connection, response))
        except Exception:
            connection.close()
            raise httpx.TransportError("Upstream request failed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--url")
    group.add_argument("--input", type=Path)
    parser.add_argument("--allowed-host", action="append")
    parser.add_argument("--provider", default=PROVIDER)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--robots", action="store_true")
    parser.add_argument("--head", action="store_true")
    parser.add_argument("--delay", type=float, default=2)
    parser.add_argument("--timeout", type=float, default=5)
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-sql", type=Path)
    args = parser.parse_args(argv)
    if not (math.isfinite(args.delay) and args.delay >= 1 and 0 < args.timeout <= 30):
        parser.error("delay must be at least 1s and timeout in (0, 30] seconds")
    try:
        configured = os.getenv("CCTV_PROBE_ALLOWED_HOSTS", "")
        hosts = args.allowed_host if args.allowed_host is not None else (configured.split(",") if configured else None)
        data = manifest(read_rows(args.input) if args.input else [{"url": args.url}], hosts=hosts, provider=args.provider)
        if args.live:
            with httpx.Client(trust_env=False, follow_redirects=False, transport=PinnedTransport()) as client:
                probe(data, client, delay=args.delay, timeout=args.timeout, robots=args.robots, head=args.head)
        output = json.dumps(data, indent=2) + "\n"
        if args.output_json:
            args.output_json.write_text(output, encoding="utf-8")
        else:
            print(output, end="")
        if args.output_sql:
            args.output_sql.write_text(sql_export(data), encoding="utf-8")
        return int(args.live and any(row["status"] != "standby" for row in data["_review"]))
    except (ValueError, TypeError, OSError, csv.Error, OverflowError):
        parser.error("Invalid candidate data or inaccessible file; check paths, URLs and metadata")


if __name__ == "__main__":
    raise SystemExit(main())
