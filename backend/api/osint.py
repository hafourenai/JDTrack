"""On-demand public hazard snapshots. One cache and one in-flight read per feed per worker."""
import asyncio
import csv
import io
import ipaddress
import json
import math
import os
import re
import socket
import ssl
from datetime import datetime, timezone
from http.client import HTTPSConnection
from time import monotonic

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from backend.cctv_security import validate_upstream_url

MAX_BYTES = 2 * 1024 * 1024
MAX_POINTS = 10000
USGS = "earthquake.usgs.gov"
FIRMS = "firms.modaps.eosdis.nasa.gov"


def endpoint(kind: str) -> tuple[str, str] | None:
    url = os.getenv(f"OSINT_{kind.upper()}_URL", "")
    host = USGS if kind == "earthquakes" else FIRMS
    prefix = f"https://{host}"
    if not url.startswith(prefix + "/") or not url.isascii() or not url.isprintable():
        return None
    path = url[len(prefix):]
    if host == USGS:
        if not re.fullmatch(r"/earthquakes/feed/v1\.0/summary/(?:all|1\.0|2\.5|4\.5|significant)_(?:hour|day|week|month)\.geojson", path):
            return None
    else:
        key = os.getenv("OSINT_FIRMS_MAP_KEY", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            return None
        if not re.fullmatch(r"/api/area/csv/\{MAP_KEY\}/[A-Za-z0-9_]+/(?:world|[-0-9.,]+)/[1-5]", path):
            return None
        path = path.replace("{MAP_KEY}", key)
    return host, path


class PublicConnection(HTTPSConnection):
    """Connect to a checked address without a second hostname lookup. TLS still verifies the provider."""

    def connect(self):
        addresses = socket.getaddrinfo(self.host, 443, type=socket.SOCK_STREAM)
        if not addresses:
            raise OSError("DNS unavailable")
        for info in addresses:
            ip = ipaddress.ip_address(info[4][0])
            validate_upstream_url(f"https://[{ip}]/" if ip.version == 6 else f"https://{ip}/")
        raw = socket.create_connection((addresses[0][4][0], 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def download(host: str, path: str, *, max_bytes=MAX_BYTES, timeout=10) -> bytes:
    # Avoid HTTP client URL logs: FIRMS credentials are embedded in the request path.
    conn = PublicConnection(host, timeout=min(5, timeout), context=ssl.create_default_context())
    deadline = monotonic() + timeout
    body = bytearray()
    try:
        conn.request("GET", path, headers={"User-Agent": "JDTrack-HazardSnapshot/1.0"})
        response = conn.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Unexpected provider response")
        while chunk := response.read1(65536):
            if monotonic() > deadline or len(body) + len(chunk) > max_bytes:
                raise DownloadLimitError("Response limit exceeded")
            body.extend(chunk)
        if response.length:
            raise ValueError("Truncated response")
        return bytes(body)
    except Exception as exc:
        # Account for bytes already consumed by failed CAP requests, without logging paths.
        exc.bytes_read = len(body)
        raise
    finally:
        conn.close()


class DownloadLimitError(ValueError):
    pass


def number(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError("Invalid measurement")
    return float(value)


def point(lon, lat, **properties):
    x, y = number(lon), number(lat)
    if x is None or y is None or not (-180 <= x <= 180 and -90 <= y <= 90):
        raise ValueError("Invalid location")
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [x, y]}, "properties": properties}


def earthquakes(body: bytes) -> list:
    feed = json.loads(body)
    if feed["type"] != "FeatureCollection" or not isinstance(feed["features"], list):
        raise ValueError("Expected GeoJSON")
    result = []
    for feature in feed["features"]:
        geometry, props = feature["geometry"], feature["properties"]
        if props.get("type", "earthquake") != "earthquake":
            continue
        if geometry["type"] != "Point":
            raise ValueError("Expected point")
        lon, lat, *depth = geometry["coordinates"]
        result.append(point(lon, lat, mag=number(props.get("mag")), depth=number(depth[0]) if depth else None,
                            time=number(props.get("time")), place=(props.get("place") or "")[:240]))
        if len(result) > MAX_POINTS:
            raise ValueError("Too many points")
    return result


def hotspots(body: bytes) -> list:
    rows = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
    if not {"latitude", "longitude", "acq_date", "acq_time"}.issubset(rows.fieldnames or []):
        raise ValueError("Expected FIRMS CSV")
    result = []
    for row in rows:
        timestamp = None
        if row["acq_date"] and row["acq_time"]:
            stamp = datetime.strptime(row["acq_date"] + row["acq_time"].zfill(4), "%Y-%m-%d%H%M")
            timestamp = int(stamp.replace(tzinfo=timezone.utc).timestamp() * 1000)
        result.append(point(row["longitude"], row["latitude"], time=timestamp,
                            brightness=number(row.get("bright_ti4") or row.get("brightness")),
                            confidence=(row.get("confidence") or "")[:24] or None, frp=number(row.get("frp"))))
        if len(result) > MAX_POINTS:
            raise ValueError("Too many points")
    return result


def cached_reader(refresh, ttl):
    lock = asyncio.Lock()
    cached = None
    expires = 0.

    async def read(target):
        nonlocal cached, expires
        async with lock:
            if cached is None or monotonic() >= expires:
                cached = await asyncio.to_thread(refresh, target)
                expires = monotonic() + ttl
            return cached

    return read


def resilient_reader(refresh, ttl, failure_ttl=45):
    """One last-good snapshot and one in-flight refresh per worker, with short failure backoff."""
    lock = asyncio.Lock()
    last_good, fetched, retry_at, stale = None, None, 0., False

    async def read(target):
        nonlocal last_good, fetched, retry_at, stale
        async with lock:
            if monotonic() >= retry_at:
                rows, timestamp = await asyncio.to_thread(refresh, target)
                stale = rows is None
                if not stale:
                    last_good, fetched = rows, timestamp
                retry_at = monotonic() + (failure_ttl if stale else ttl)
            return last_good, fetched, stale

    return read


def handler(kind, source, normalize, ttl):
    def envelope(status, message, features=None):
        return JSONResponse({"status": status, "source": source, "message": message,
                             "fetched_at": datetime.now(timezone.utc).isoformat() if status == "ok" else None,
                             "count": len(features or []), "features": features or []})

    def refresh(target):
        try:
            features = normalize(download(*target))
            return envelope("ok", "" if features else "Tidak ada titik", features)
        except Exception:
            # Provider errors can include credentials or raw upstream data.
            return envelope("unavailable", "Tidak tersedia")

    read = cached_reader(refresh, ttl)

    async def snapshot():
        if os.getenv(f"OSINT_{kind.upper()}_ENABLED") != "1":
            return envelope("disabled", "Feed dinonaktifkan")
        target = endpoint(kind)
        if not target:
            return envelope("unconfigured", "Feed belum dikonfigurasi")
        return await read(target)

    return snapshot


def create_osint_router():
    router = APIRouter(prefix="/api/osint")
    router.get("/earthquakes")(handler("earthquakes", "USGS", earthquakes, 300))
    router.get("/wildfires")(handler("wildfires", "NASA FIRMS", hotspots, 1200))
    return router
