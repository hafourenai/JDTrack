"""Local, read-only Open-KRL station departures."""
import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "openkrl" / "schedule.json"
LINES = frozenset(("bogor", "cikarang", "rangkasbitung", "tangerang"))


@lru_cache(maxsize=1)
def load_bundle():
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def create_openkrl_router():
    router = APIRouter()

    @router.get("/api/openkrl/{line}/{station}")
    def schedule(line: str, station: str):
        line = line.strip().lower()
        station = station.strip().upper()
        if line not in LINES:
            raise HTTPException(404, "Unknown KRL line")
        bundle = load_bundle()
        item = bundle["lines"][line].get(station)
        if item is None:
            raise HTTPException(404, "Unknown KRL station")
        captures = bundle["metadata"]["captures"]
        return {"metadata": bundle["metadata"], "line": line, "station": station,
                "openkrl_station_id": item["openkrl_station_id"],
                "available_day_types": [day for day in ("weekday", "saturday", "sunday") if captures[day]],
                "departures": {day: item["departures"].get(day, []) for day in ("weekday", "saturday", "sunday")}}

    return router
