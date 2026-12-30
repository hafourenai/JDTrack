"""Read-only, dated station departures for the Bogor line."""
import asyncio
from datetime import datetime
from time import monotonic
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException

WIB = ZoneInfo("Asia/Jakarta")
STATIONS = frozenset("BOO CLT BJD CTA DP DPB POC UI UP LNA TNT PSM PSMB DRN CW TEB MRI CKI GDD JUA SW MGB JAY JAKK PDRG CBN NMO".split())
BASE = "https://api.comuline.com/v1/schedule"


def daily_departures(payload, station):
    if not isinstance(payload, dict) or payload.get("metadata", {}).get("success") is not True:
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


def create_comuline_router():
    router = APIRouter()
    cache = {}
    locks = {station: asyncio.Lock() for station in STATIONS}

    @router.get("/api/comuline/bogor/{station}")
    async def schedule(station: str):
        if station not in STATIONS:
            raise HTTPException(404, "Unknown Bogor station")
        async with locks[station]:
            cached = cache.get(station)
            if not cached or monotonic() >= cached[0]:
                try:
                    async with httpx.AsyncClient(timeout=8) as client:
                        response = await client.get(f"{BASE}/{station}")
                        response.raise_for_status()
                    days = daily_departures(response.json(), station)
                except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                    raise HTTPException(503, "Jadwal Comuline belum tersedia") from None
                cache[station] = monotonic() + 300, days
            return {"station": station, "timezone": "Asia/Jakarta", "days": cache[station][1]}

    return router
