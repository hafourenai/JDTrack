"""Local, read-only archive and date-scoped KCI station departures."""
from datetime import date
import json
from functools import lru_cache
from pathlib import Path
import re

from fastapi import APIRouter, HTTPException, Query

from backend.api.kci_trip import load_trip_details
from backend.api.lrtj_trip import load_lrtj_trip_details
from backend.api.gapeka_trip import load_gapeka_details, gapeka_itinerary, gapeka_departures

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "openkrl" / "schedule.json"
LINES = frozenset(("bogor", "cikarang", "rangkasbitung", "tangerang", "tanjungpriuk"))


@lru_cache(maxsize=1)
def load_bundle():
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def load_kci_snapshot_board(static_dir: Path | None):
    if static_dir is None:
        return None
    manifest_path = static_dir / "manifest.json"
    if not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    filename = manifest.get("files", {}).get("kci_departures")
    if filename is None:
        return None
    version = manifest.get("version", "")
    if not re.fullmatch(r"[a-f0-9]{16}", version) or filename != f"kci_departures-{version}.json":
        raise ValueError("Invalid KCI snapshot board manifest")
    board = json.loads((static_dir / filename).read_text(encoding="utf-8"))
    if (board.get("source") != "kci_snapshot" or board.get("partial") is not True
            or not isinstance(board.get("lines"), dict)):
        raise ValueError("Invalid KCI snapshot board")
    capture = date.fromisoformat(board["capture_date"])
    if capture.isoformat() != board["capture_date"]:
        raise ValueError("Invalid KCI capture date")
    return board


def create_openkrl_router(static_dir: Path | None = None, *, allow_archived: bool = True):
    router = APIRouter()
    snapshot = load_kci_snapshot_board(static_dir)

    @lru_cache(maxsize=1)
    def trip_details():
        if snapshot is None or static_dir is None:
            return {}
        return load_trip_details(static_dir, snapshot["capture_date"])

    @router.get("/api/kci/trip")
    def kci_trip(vehicle_id: str = Query(max_length=200)):
        item = trip_details().get(vehicle_id)
        if item is None:
            raise HTTPException(404, "No matching dated KCI itinerary")
        return item

    @lru_cache(maxsize=1)
    def lrtj_details():
        if static_dir is None or not (static_dir / "manifest.json").is_file():
            return {}
        return load_lrtj_trip_details(static_dir)

    @router.get("/api/lrtj/trip")
    def lrtj_trip(vehicle_id: str = Query(max_length=200)):
        item = lrtj_details().get(vehicle_id)
        if item is None:
            raise HTTPException(404, "No matching dated LRT Jakarta itinerary")
        return item

    @lru_cache(maxsize=1)
    def gapeka_details():
        if static_dir is None or not (static_dir / "manifest.json").is_file():
            return {}
        return load_gapeka_details(static_dir)

    @router.get("/api/gapeka/trip")
    def gapeka_trip(vehicle_id: str = Query(max_length=200)):
        item = gapeka_itinerary(gapeka_details(), vehicle_id)
        if item is None:
            raise HTTPException(404, "No matching planned GAPEKA itinerary")
        return item

    @router.get("/api/openkrl/{line}/{station}")
    def schedule(line: str, station: str, service_date: date | None = None):
        line = line.strip().lower()
        station = station.strip().upper()
        if line not in LINES and not (line == "basoetta" and service_date is not None):
            raise HTTPException(404, "Unknown KRL line")
        # The exact dated partial snapshot wins only on its explicitly selected
        # lines. Never fill gaps with mismatched historical Open-KRL rows.
        if (snapshot is not None and line in snapshot["lines"] and
                (service_date is None or service_date.isoformat()==snapshot["capture_date"])):
            capture = snapshot["capture_date"]
            weekday = date.fromisoformat(capture).weekday()
            day_type = "saturday" if weekday == 5 else "sunday" if weekday == 6 else "weekday"
            rows = snapshot["lines"][line].get(station)
            if rows is None and station not in load_bundle()["lines"].get(line, {}):
                raise HTTPException(404, "Unknown KRL station")
            return {
                "metadata": {"source": "kci_snapshot", "capture_date": capture,
                             "partial": True, "station_observed": rows is not None,
                             "captures": {day: capture if day == day_type else None
                                          for day in ("weekday", "saturday", "sunday")}},
                "line": line, "station": station, "openkrl_station_id": station,
                "available_day_types": [day_type],
                "departures": {day: (rows or []) if day == day_type else []
                               for day in ("weekday", "saturday", "sunday")},
            }
        if service_date is not None:
            day_type = "saturday" if service_date.weekday()==5 else "sunday" if service_date.weekday()==6 else "weekday"
            extra = {}
            planned=gapeka_departures(gapeka_details(),line,station,service_date,extra)
            return {"metadata":{"source":"gapeka_planned" if planned is not None else "unavailable",
                                "capture_date":service_date.isoformat(),"partial":True, **extra,
                                "captures":{d:service_date.isoformat() if d==day_type and planned is not None else None
                                            for d in ("weekday","saturday","sunday")}},
                    "line":line,"station":station,"openkrl_station_id":station if planned is not None else None,
                    "available_day_types":[day_type] if planned is not None else [],
                    "departures":{d:planned if d==day_type and planned is not None else []
                                  for d in ("weekday","saturday","sunday")}}
        bundle = load_bundle()
        item = bundle["lines"].get(line,{}).get(station)
        if item is None:
            raise HTTPException(404, "Unknown KRL station")
        captures = bundle["metadata"]["captures"]
        if not allow_archived:
            return {"metadata": {"source": "unavailable", "captures": captures}, "line": line, "station": station,
                    "openkrl_station_id": None, "available_day_types": [],
                    "departures": {day: [] for day in ("weekday", "saturday", "sunday")}}
        return {"metadata": bundle["metadata"], "line": line, "station": station,
                "openkrl_station_id": item["openkrl_station_id"],
                "available_day_types": [day for day in ("weekday", "saturday", "sunday") if captures[day]],
                "departures": {day: item["departures"].get(day, []) for day in ("weekday", "saturday", "sunday")}}

    return router
