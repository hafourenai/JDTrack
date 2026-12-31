"""Route-level schedule evidence shared by importers and telemetry producers."""
import re
from datetime import date
from typing import Literal, get_args
from urllib.parse import urlsplit

PersistedScheduleProvenance = Literal["synthetic_estimate", "gtfs_unverified", "headway_only", "verified_official"]
ScheduleProvenance = Literal[PersistedScheduleProvenance, "kci_snapshot_unverified", "lrtj_snapshot_unverified"]
SNAPSHOT_PREFIXES = {"kci_snapshot_unverified": "kci", "lrtj_snapshot_unverified": "lrtj"}
SOURCE_FIELDS = ("source_label", "source_url", "source_retrieved_at", "source_effective_from",
                 "source_effective_until", "source_sha256", "license", "attribution")
TJ_SOURCE = {
    "schedule_provenance": "gtfs_unverified",
    "source_label": "GTFS TransJakarta",
    "source_url": "https://ppid.transjakarta.co.id/informasi/berkala",
    "license": "CC BY 4.0",
    "attribution": "PT Transportasi Jakarta",
}


def provenance(value, route_id="") -> ScheduleProvenance:
    if value in get_args(ScheduleProvenance):
        return value
    tj = isinstance(route_id, str) and route_id.startswith("TJ:")
    return "gtfs_unverified" if value is None and tj else "synthetic_estimate"


def iso_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"Expected YYYY-MM-DD, got {value!r}")
    return date.fromisoformat(value)


def route_metadata(raw):
    kind = provenance(raw.get("schedule_provenance"), raw.get("route_id", ""))
    defaults = TJ_SOURCE if kind == "gtfs_unverified" and raw.get("route_id", "").startswith("TJ:") else {}
    fields = {key: raw.get(key, defaults.get(key)) for key in SOURCE_FIELDS}
    if kind == "verified_official" or kind in SNAPSHOT_PREFIXES:
        if not all(isinstance(fields[k], str) and fields[k].strip()
                   for k in ("source_label", "source_url", "source_retrieved_at", "source_sha256")):
            raise ValueError("Sourced schedule requires label, URL, retrieval date and SHA-256")
        url = urlsplit(fields["source_url"])
        if url.scheme not in ("https", "http") or not url.hostname:
            raise ValueError("Invalid official source URL")
        if not re.fullmatch("[0-9a-f]{64}", fields["source_sha256"]):
            raise ValueError("Invalid official source SHA-256")
    for key in ("source_retrieved_at", "source_effective_from", "source_effective_until"):
        if fields[key] is not None:
            iso_date(fields[key])
    start, end = fields["source_effective_from"], fields["source_effective_until"]
    if start and end and start > end:
        raise ValueError("Schedule effective dates reversed")
    if kind in SNAPSHOT_PREFIXES and (
        not start or start != end or start != fields["source_retrieved_at"]
    ):
        raise ValueError("Schedule snapshot must be restricted to its capture date")
    return {"schedule_provenance": kind, **fields}


def is_schedule_currently_effective(route, reference_date: date) -> bool:
    if route.get("schedule_provenance") != "verified_official":
        return False
    start, end = route.get("source_effective_from"), route.get("source_effective_until")
    try:
        return ((start is None or reference_date >= iso_date(start))
                and (end is None or reference_date <= iso_date(end)))
    except ValueError:
        return False


def vehicle_schedule(route):
    try:
        meta = route_metadata(route)
    except ValueError:
        # Partially migrated or malformed route evidence must never unlock a schedule.
        meta = route_metadata({"route_id": route.get("route_id", "")})
    return {
        "schedule_provenance": meta["schedule_provenance"],
        "schedule_source_label": meta["source_label"],
        "schedule_effective_from": meta["source_effective_from"],
        "schedule_effective_until": meta["source_effective_until"],
        "schedule_attribution": meta["attribution"],
        "schedule_license": meta["license"],
    }


def trusted_schedule_window(route) -> tuple[date, date] | None:
    """Public tracking requires a bounded, reviewed timetable or dated KCI capture."""
    try:
        meta = route_metadata(route)
        if meta["schedule_provenance"] != "verified_official" and meta["schedule_provenance"] not in SNAPSHOT_PREFIXES:
            return None
        start = iso_date(meta["source_effective_from"])
        end = iso_date(meta["source_effective_until"])
        return start, end
    except (TypeError, ValueError, KeyError):
        return None


def trusted_trip(route, trip) -> bool:
    window = trusted_schedule_window(route)
    if window is None:
        return False
    prefix = SNAPSHOT_PREFIXES.get(route.get("schedule_provenance"))
    if prefix:
        day = window[0].isoformat()
        return trip.get("service_date") == day and str(trip.get("trip_id", "")).startswith(f"{prefix}:{day}:")
    return True


def audited_schedule_data(data: dict) -> dict:
    """Exclude unaudited schedule entries, preserving all geometry and route metadata."""
    routes = {r["route_id"]: r for r in data["routes"]}
    trips = [t for t in data["trips"] if trusted_trip(routes.get(t["route_id"], {}), t)]
    kept = {t["trip_id"] for t in trips}
    return {**data, "trips": trips, "stop_times": [t for t in data["stop_times"] if t["trip_id"] in kept]}


def trusted_vehicle_state(state) -> bool:
    """Guard public API against stale/ineligible scheduler output; never hide GPS/crowd."""
    if state.source in ("live_gps", "crowd"):
        return True
    if state.schedule_provenance != "verified_official" and state.schedule_provenance not in SNAPSHOT_PREFIXES:
        return False
    try:
        day = iso_date(state.vehicle_id.split(":", 1)[0])
        start = iso_date(state.schedule_effective_from)
        end = iso_date(state.schedule_effective_until)
        if not (start <= day <= end and state.schedule_source_label):
            return False
        prefix = SNAPSHOT_PREFIXES.get(state.schedule_provenance)
        if prefix:
            return start == end == day and state.vehicle_id.startswith(f"{day}:{prefix}:{day}:")
        return True
    except (ValueError, TypeError, AttributeError):
        return False
