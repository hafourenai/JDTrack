from collections import defaultdict
from pathlib import Path
import json

from backend.schedule import trusted_trip


def load_trip_details(root: Path, capture: str) -> dict:
    """Index date-scoped KCI itineraries from the same audited bundle as the map."""
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schedule_audit") != "trusted_only":
        return {}
    version = manifest["version"]
    data = {}
    for group in ("core", "patterns", "rest"):
        filename = f"{group}-{version}.json"
        if manifest["files"].get(group) != filename:
            return {}
        data.update(json.loads((root / filename).read_text(encoding="utf-8")))
    routes = {r["route_id"]: r for r in data["routes"]}
    patterns = {p["pattern_id"]: p for p in data["patterns"]}
    names = {s["stop_id"]: s["name"] for s in data["stops"]}
    times = defaultdict(list)
    for row in data["stop_times"]:
        times[row["trip_id"]].append(row)

    result = {}
    for trip in data["trips"]:
        route = routes.get(trip["route_id"], {})
        trip_id = trip["trip_id"]
        if (route.get("schedule_provenance") != "kci_snapshot_unverified"
                or trip.get("service_date") != capture or not trusted_trip(route, trip)):
            continue
        pattern = patterns.get(trip["pattern_id"], {})
        refs = sorted(pattern.get("stops", []), key=lambda s: s["stop_seq"])
        rows = sorted(times[trip_id], key=lambda s: s["stop_seq"])
        if (pattern.get("route_id") != trip["route_id"] or len(rows) < 2
                or [s["stop_seq"] for s in refs] != [s["stop_seq"] for s in rows]
                or any(s["stop_id"] not in names for s in refs)):
            continue
        itinerary = []
        for i, (ref, row) in enumerate(zip(refs, rows)):
            # KCI has one timestamp per stop. The pilot uses that timestamp as
            # its departure anchor; intermediate arrivals are model estimates.
            # The terminal anchor is returned as-is, not as a confirmed arrival.
            itinerary.append({
                "stop_id": ref["stop_id"],
                "name": names[ref["stop_id"]],
                "source_seconds": row["departure_sec"],
                "estimated_arrival_seconds": row["arrival_sec"] if 0 < i < len(rows) - 1 else None,
            })
        vehicle_id = f"{capture}:{trip_id}"
        result[vehicle_id] = {
            "vehicle_id": vehicle_id,
            "train_number": trip["train_number"],
            "route_id": trip["route_id"],
            "capture_date": capture,
            "source": "kci_snapshot",
            "partial": True,
            "origin": itinerary[0]["name"],
            "destination": itinerary[-1]["name"],
            "stops": itinerary,
        }
    return result
