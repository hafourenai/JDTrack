"""Route-level schedule evidence shared by importers and telemetry producers."""
import re
from datetime import date
from typing import Literal, get_args
from urllib.parse import urlsplit

PersistedScheduleProvenance = Literal["synthetic_estimate", "gtfs_unverified", "headway_only", "verified_official"]
ScheduleProvenance = Literal[PersistedScheduleProvenance, "kci_snapshot_unverified", "lrtj_snapshot_unverified", "gapeka_planned"]
GAPEKA_PLANNED = "gapeka_planned"
KCI_SHA = "cfd2a9cc45c80e31c68aa0483d57218e989dfa3cb41bf614cb76116daa8cd293"
KCI_URI = "urn:sha256:" + KCI_SHA
KCI_LABEL = "Jadwal resmi KCI"


def official_kci(plan):
    return (plan.get("source_sha256") == KCI_SHA and plan.get("source_url") == KCI_URI
            and plan.get("source_label") == KCI_LABEL and plan.get("source_retrieved_at") == "2027-01-02")


GAPEKA_SHA = "5149c60ca7a739081bf32e13779bd574f89f2e4665fb5e2b1dcda247899710a4"
GAPEKA_URL = "https://djka.kemenhub.go.id/uploads/202611/KP%20DJKA%20116%20TAHUN%202026%20GAPEKA%20JAWA.pdf"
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
    if kind in ("verified_official", GAPEKA_PLANNED) or kind in SNAPSHOT_PREFIXES:
        if not all(isinstance(fields[k], str) and fields[k].strip()
                   for k in ("source_label", "source_url", "source_retrieved_at", "source_sha256")):
            raise ValueError("Sourced schedule requires label, URL, retrieval date and SHA-256")
        url = urlsplit(fields["source_url"])
        if not (kind == GAPEKA_PLANNED and official_kci(raw)) and (url.scheme not in ("https", "http") or not url.hostname):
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
    if kind == GAPEKA_PLANNED and fields["source_label"] == KCI_LABEL and not official_kci(raw):
        raise ValueError("Invalid KCI timetable evidence")
    if kind == GAPEKA_PLANNED and (not start or not end or end < start or
            (not official_kci(raw) and (fields["source_sha256"] != GAPEKA_SHA or fields["source_url"] != GAPEKA_URL)) or
            not raw.get("route_id", "").startswith("KRL:")):
        raise ValueError("Invalid GAPEKA baseline evidence")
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
        if meta["schedule_provenance"] not in ("verified_official", GAPEKA_PLANNED) and meta["schedule_provenance"] not in SNAPSHOT_PREFIXES:
            return None
        start = iso_date(meta["source_effective_from"])
        end = iso_date(meta["source_effective_until"])
        return start, end
    except (TypeError, ValueError, KeyError):
        return None


def planned_trip_schedule(route, trip):
    """Only a reviewed, bounded, per-trip GAPEKA plan may override route metadata."""
    plan = trip.get("gapeka_plan")
    if not isinstance(plan, dict):
        return None
    meta = {**plan, "route_id": route.get("route_id")}
    tid = trip.get("trip_id", "")
    expected = f"gapeka:{route.get('route_id', '').removeprefix('KRL:')}:{trip.get('train_number', '')}"
    if (meta.get("schedule_provenance") != GAPEKA_PLANNED or tid != expected
            or not re.fullmatch(r"[0-9]+[AF]?(?:/[0-9]+[AF]?)?" if official_kci(plan) else r"[0-9]+",
                                  str(trip.get("train_number", "")))
            or trip.get("service_date") is not None):
        return None
    if official_kci(plan):
        row = trip.get("kci_row", {})
        if not isinstance(row, dict) or route.get("route_id") != "KRL:" + str(row.get("line")):
            return None
        if row.get("line") not in {"BOGOR","CIKARANG","TANGERANG","RANGKAS","TANJUNG_PRIUK","BASOETTA"}:
            return None
        if row.get("train_numbers") != trip["train_number"].split("/"):
            return None
        mask = {"regular_no_exception_printed":127, "weekday_except_national_holidays":31}.get(row.get("calendar"))
        if mask is None or trip.get("service_mask") != mask:
            return None
    window = trusted_schedule_window(meta)
    if window is None or (window[1]-window[0]).days > 31:
        return None
    try:
        blocked = plan["excluded_service_dates"]
        if not isinstance(blocked, list) or any(not isinstance(x, str) for x in blocked):
            return None
        dates = {iso_date(x) for x in blocked}
    except (KeyError,TypeError,ValueError):
        return None
    return meta, window, dates


def dated_snapshot_routes(data):
    routes = {r["route_id"]: r for r in data["routes"]}
    return {(iso_date(t["service_date"]),t["route_id"]) for t in data["trips"]
            if t.get("service_date") and not t.get("gapeka_plan")
            and trusted_trip(routes.get(t["route_id"],{}),t)}


def planned_day_allowed(route, trip, day, dated_routes):
    plan = planned_trip_schedule(route, trip)
    return bool(plan and plan[1][0] <= day <= plan[1][1] and
                day not in plan[2] and (day,trip["route_id"]) not in dated_routes and
                (trip["service_mask"] & (1<<day.weekday())))


def trusted_trip(route, trip) -> bool:
    if "gapeka_plan" in trip:
        return planned_trip_schedule(route, trip) is not None
    if route.get("schedule_provenance") == GAPEKA_PLANNED:
        return False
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
    if state.schedule_provenance not in ("verified_official", GAPEKA_PLANNED) and state.schedule_provenance not in SNAPSHOT_PREFIXES:
        return False
    try:
        day = iso_date(state.vehicle_id.split(":", 1)[0])
        start = iso_date(state.schedule_effective_from)
        end = iso_date(state.schedule_effective_until)
        if not (start <= day <= end and state.schedule_source_label):
            return False
        if state.schedule_provenance == GAPEKA_PLANNED:
            return state.route_id.startswith("KRL:") and state.vehicle_id.startswith(f"{day}:gapeka:{state.route_id.removeprefix('KRL:')}:")
        prefix = SNAPSHOT_PREFIXES.get(state.schedule_provenance)
        if prefix:
            return start == end == day and state.vehicle_id.startswith(f"{day}:{prefix}:{day}:")
        return True
    except (ValueError, TypeError, AttributeError):
        return False
