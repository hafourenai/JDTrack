"""Read-only, dated station departures for the Bogor line."""
import asyncio
from datetime import datetime, timezone
from time import monotonic
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException

WIB = ZoneInfo("Asia/Jakarta")
STATIONS = frozenset("BOO CLT BJD CTA DP DPB POC UI UP LNA TNT PSM PSMB DRN CW TEB MRI CKI GDD JUA SW MGB JAY JAKK PDRG CBN NMO".split())
BASE = "https://api.comuline.com/v1/schedule"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SUCCESS_TTL = 300
FAILURE_TTL = 45


class UpstreamFailure(Exception):
    """An upstream response cannot safely be used as a schedule."""


def daily_departures(payload, station):
    if not isinstance(payload, dict) or not isinstance(payload.get("metadata"), dict):
        raise ValueError("Invalid Comuline response")
    if payload["metadata"].get("success") is not True:
        raise ValueError("Invalid Comuline response")
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ValueError("Missing Comuline schedule")
    departures = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid schedule row")
        if row.get("station_id") != station or row.get("line") != "COMMUTER LINE BOGOR":
            continue
        destination = row.get("station_destination_id")
        if destination == station:
            continue
        train = row.get("train_id")
        if not all(isinstance(x, str) and x.strip() for x in (train, destination, row.get("departs_at"))):
            raise ValueError("Incomplete departure")
        stamp = datetime.fromisoformat(row["departs_at"])
        if stamp.tzinfo is None:
            raise ValueError("Missing departure timezone")
        local = stamp.astimezone(WIB)
        departures.add((local.date().isoformat(), local.strftime("%H:%M:%S"), train, destination))
    days = {}
    for day, time, train, dest in sorted(departures):
        days.setdefault(day, []).append({"time": time, "train": train, "destination": dest})
    return days


async def _read_json(response):
    length = response.headers.get("content-length", "").strip()
    if length.isdecimal() and int(length) > MAX_RESPONSE_BYTES:
        raise UpstreamFailure
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
            raise UpstreamFailure
        body.extend(chunk)
    try:
        return httpx.Response(200, content=bytes(body)).json()
    except (ValueError, UnicodeDecodeError):
        raise UpstreamFailure from None


def create_comuline_router():
    router = APIRouter()
    cache = {}
    failures = {}
    # Per-station locks coalesce misses in this process; revisit if api scales to multiple workers.
    locks = {station: asyncio.Lock() for station in STATIONS}

    @router.get("/api/comuline/bogor/{station}")
    async def schedule(station: str):
        station = station.strip().upper()
        if station not in STATIONS:
            raise HTTPException(404, "Unknown Bogor station")
        async with locks[station]:
            now = monotonic()
            cached = cache.get(station)
            if cached and now < cached["expires_at"]:
                return {"station": station, "timezone": "Asia/Jakarta", "days": cached["days"],
                        "fetched_at": cached["fetched_at"], "stale": False}
            if failures.get(station, 0) > now:
                if cached:
                    return {"station": station, "timezone": "Asia/Jakarta", "days": cached["days"],
                            "fetched_at": cached["fetched_at"], "stale": True}
                raise HTTPException(503, "Jadwal Comuline belum tersedia")
            try:
                async with httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
                    async with client.stream("GET", f"{BASE}/{station}") as response:
                        if not 200 <= response.status_code < 300:
                            raise UpstreamFailure
                        payload = await _read_json(response)
                days = daily_departures(payload, station)
            except (httpx.HTTPError, UpstreamFailure, ValueError, TypeError, AttributeError, OverflowError):
                failures[station] = monotonic() + FAILURE_TTL
                if cached:
                    return {"station": station, "timezone": "Asia/Jakarta", "days": cached["days"],
                            "fetched_at": cached["fetched_at"], "stale": True}
                raise HTTPException(503, "Jadwal Comuline belum tersedia") from None
            fetched_at = datetime.now(timezone.utc).isoformat()
            cache[station] = {"expires_at": monotonic() + SUCCESS_TTL, "days": days, "fetched_at": fetched_at}
            failures.pop(station, None)
            return {"station": station, "timezone": "Asia/Jakarta", "days": days,
                    "fetched_at": fetched_at, "stale": False}

    return router
