"""Offline KCI timetable pilot. Does not publish data, write Redis or deploy.
The source has one time per stop. For this pilot only, treat it as a
departure anchor except at the terminus, and infer arrival/dwell conservatively.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path

from backend.store import MemoryStore
from backend.workers.transit_simulator import (
    ActiveTrip, ScheduleIndex, WIB, flush_to_redis, load_snapshots,
    motion_details, step_trip,
)

ROOT = Path(__file__).resolve().parents[1]
ROUTES = {"KRL:BOGOR", "KRL:CIKARANG"}
ALIASES = {"TLM": "MTM", "SUDB": "BNC", "CC": "CCY", "THI": "TTI"}
# Visual QA envelope, not a verified operational speed limit.
MAX_ESTIMATED_SPEED_MPS = 120 / 3.6
MAX_DWELL_SEC = 20
NORMAL_TRAVEL_MPS = MAX_ESTIMATED_SPEED_MPS * 0.65


def station_code(code: str) -> str:
    return "KRL:" + ALIASES.get(code, code)


def reviewed_next_day_ids(snapshot: Path, capture_day: date, source: dict, raw: bytes) -> frozenset[str]:
    """Read optional local date evidence bound to this exact capture, never infer by clock alone."""
    sidecar = snapshot.with_suffix('.service-days.json')
    if not sidecar.is_file():
        return frozenset()
    review = json.loads(sidecar.read_text(encoding='utf-8'))
    ids = review.get('next_day_train_ids')
    sources = review.get('sources')
    if (review.get('capture_date') != capture_day.isoformat()
            or review.get('snapshot_sha256') != hashlib.sha256(raw).hexdigest()
            or not isinstance(ids, list) or not all(isinstance(x, str) for x in ids)
            or len(set(ids)) != len(ids)
            or not isinstance(sources, list) or not sources
            or not all(isinstance(x, str) and x.startswith('https://') for x in sources)):
        raise ValueError('Invalid or mismatched service-day evidence')
    known = source['records_by_capture_date'][capture_day.isoformat()]['itineraries']
    for tid in ids:
        if tid not in known or known[tid]['rows'][0]['time_est'] >= '06:00:00':
            raise ValueError('Unknown or non-early next-day itinerary in evidence')
    return frozenset(ids)


def service_seconds(rows: list[dict], *, next_day: bool = False) -> list[int]:
    stamps: list[int] = []
    for row in rows:
        h, m, s = map(int, row["time_est"].split(":"))
        value = h * 3600 + m * 60 + s
        if not stamps and next_day:
            value += 86400
        if stamps:
            previous = stamps[-1]
            day_offset = previous // 86400
            value += day_offset * 86400
            if previous % 86400 >= 22 * 3600 and value % 86400 < 3 * 3600:
                value += 86400
            if value <= previous:
                raise ValueError("non-increasing timetable")
        stamps.append(value)
    return stamps


def estimate_arrivals(anchors: list[int], distances: list[float]) -> list[int]:
    if len(anchors) != len(distances) or len(anchors) < 2:
        raise ValueError("mismatched timetable")
    arrivals = [anchors[0]]
    for i in range(1, len(anchors)):
        span = anchors[i] - anchors[i - 1]
        distance = distances[i] - distances[i - 1]
        if span <= 0 or distance <= 0 or distance / span > MAX_ESTIMATED_SPEED_MPS:
            raise ValueError("segment cannot meet the visual speed envelope")
        # Reserve enough running time for gentle acceleration in the usual case.
        # Never invent dwell at a terminus, or in a short interval without slack.
        dwell = 0 if i == len(anchors) - 1 else max(
            0, min(MAX_DWELL_SEC, span - math.ceil(distance / NORMAL_TRAVEL_MPS))
        )
        arrivals.append(anchors[i] - dwell)
    return arrivals


def build_pilot(source: dict, base: dict, capture_day: date, *,
                next_day_ids: frozenset[str] = frozenset()) -> tuple[dict, dict]:
    day = source["records_by_capture_date"][capture_day.isoformat()]
    routes = {r["route_id"]: r for r in base["routes"] if r["route_id"] in ROUTES}
    by_route = {rid: [p for p in base["patterns"] if p["route_id"] == rid] for rid in routes}
    patterns: dict[str, dict] = {}
    trips, times = [], []
    rejected: dict[str, str] = {}
    line_counts: Counter[str] = Counter()
    dwell_counts: Counter[int] = Counter()
    for tid, entry in day["itineraries"].items():
        rows = entry["rows"]
        line = rows[0]["ka_name"].removeprefix("COMMUTER LINE ")
        rid = "KRL:" + line
        if rid not in routes:
            continue
        seq = [station_code(row["station_id"]) for row in rows]
        matches = []
        for p in by_route[rid]:
            codes = [s["stop_id"] for s in p["stops"]]
            for i in range(len(codes) - len(seq) + 1):
                if codes[i:i + len(seq)] == seq:
                    matches.append((len(codes) - len(seq), p["pattern_id"], i, p))
        if not matches:
            rejected[tid] = "no contiguous rail geometry"
            continue
        _, old_id, offset, p = min(matches, key=lambda x: x[:3])
        stops = p["stops"][offset:offset + len(seq)]
        distances = [s["stop_dist_m"] for s in stops]
        try:
            anchors = service_seconds(rows, next_day=tid in next_day_ids)
            arrivals = estimate_arrivals(anchors, distances)
        except ValueError as exc:
            rejected[tid] = str(exc)
            continue
        pid = f"{old_id}:kci:{offset}:{len(seq)}"
        patterns.setdefault(pid, {
            **p, "pattern_id": pid, "max_estimated_speed_mps": MAX_ESTIMATED_SPEED_MPS,
            "stops": [{**s, "stop_seq": i} for i, s in enumerate(stops)],
        })
        trips.append({
            "trip_id": tid, "route_id": rid, "pattern_id": pid,
            "service_date": capture_day.isoformat(),
            "service_mask": 1 << capture_day.weekday(),
            "start_sec": anchors[0], "end_sec": anchors[-1],
            "train_number": tid, "headsign": rows[-1]["station_name"],
            "car_count": 10, "car_length_m": 20,
        })
        for i, (arr, dep) in enumerate(zip(arrivals, anchors)):
            times.append({"trip_id": tid, "stop_seq": i, "arrival_sec": arr, "departure_sec": dep})
            if 0 < i < len(anchors) - 1:
                dwell_counts[dep - arr] += 1
        line_counts[line] += 1
    data = {
        "routes": [{**r, "schedule_provenance": "synthetic_estimate",
                    "source_label": "KCI timetable snapshot; pilot, not verified service day",
                    "source_retrieved_at": capture_day.isoformat()}
                   for r in routes.values()],
        "patterns": list(patterns.values()), "stops": base["stops"],
        "trips": trips, "stop_times": times, "corridor_map": [],
    }
    return data, {"line_counts": dict(line_counts), "rejected": rejected,
                  "dwell_seconds_histogram": dict(sorted(dwell_counts.items()))}


def validate_pilot(index: ScheduleIndex) -> dict:
    checks = 0
    peak_kmh = 0.0
    for t, p, _, mode, arrivals, departures in index.templates:
        probe = ActiveTrip(t["trip_id"], t["route_id"], p, 0, arrivals, departures,
                           t["start_sec"], t["end_sec"], mode_category=mode)
        for i, (start, end) in enumerate(zip(departures, arrivals[1:])):
            # Each travel segment starts and ends at the exact station and time.
            for n in range(21):
                f = n / 20
                probe.progress_sec = start + (end - start) * f - probe.start_sec
                motion = motion_details(probe)
                if motion.speed_mps > MAX_ESTIMATED_SPEED_MPS + 1e-7:
                    raise AssertionError(f"speed envelope exceeded: {t['trip_id']} stop {i}")
                if n == 0:
                    assert abs(motion.dist_m - p.stop_distances[i]) < .01
                if n == 20:
                    assert abs(motion.dist_m - p.stop_distances[i+1]) < .01
                peak_kmh = max(peak_kmh, motion.speed_mps * 3.6)
                checks += 1
            # During inferred dwell at the next station, the vehicle cannot move.
            if departures[i+1] > arrivals[i+1]:
                probe.progress_sec = (departures[i+1]+arrivals[i+1])/2 - probe.start_sec
                m = motion_details(probe)
                assert m.speed_mps == 0 and m.status == "STOPPED_AT"
                assert abs(m.dist_m-p.stop_distances[i+1]) < .01
                checks += 1
    return {"motion_checks": checks, "peak_estimated_kmh": round(peak_kmh, 2)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--at", default="10:30", help="Time in WIB on the capture date")
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    source = json.loads(raw)
    ids = reviewed_next_day_ids(args.snapshot, args.date, source, raw)
    data, report = build_pilot(source, load_snapshots(str(ROOT / "data" / "static")), args.date, next_day_ids=ids)
    index = ScheduleIndex(data)
    if len(index.templates) != len(data["trips"]):
        raise RuntimeError("Simulator omitted a trip")
    report.update(validate_pilot(index))
    now = datetime.fromisoformat(f"{args.date.isoformat()}T{args.at}").replace(tzinfo=WIB)
    if now.date() != args.date:
        raise ValueError("Preview must stay on capture date")
    active = index.due(now)
    states = []
    for trip in active:
        if step_trip(trip, now, {}) is None:
            continue
        state = step_trip(trip, now + timedelta(seconds=5), {})
        if state is not None:
            assert state.is_estimated and state.source == "schedule_sim"
            states.append(state)
    report["preview_at_wib"] = now.isoformat()
    report["preview_active"] = len(active)
    report["preview_states"] = flush_to_redis(MemoryStore(), states)
    report["notice"] = "Single timestamp; arrival and dwell are inferred. 120 km/h is a visual QA envelope, not an official speed limit. No production data changed."
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
