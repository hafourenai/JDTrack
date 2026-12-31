"""Capture and audit public MRT Jakarta departure timetables, without activating them."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from typing import NamedTuple

import httpx

SOURCE = "https://www.jakartamrt.co.id/jadwal-keberangkatan"
API = "https://beweb-dev.jakartamrt.co.id/middleware/api/datum"
STATIONS = {
    "LBB": "stasiun-lebak-bulus",
    "FTM": "stasiun-fatmawati-indomaret",
    "CPR": "stasiun-cipete-raya",
    "HJN": "stasiun-haji-nawi",
    "BLA": "stasiun-mrt-blok-a-visa",
    "BLM": "stasiun-blok-m-bca",
    "ASN": "stasiun-asean",
    "SNY": "stasiun-senayan-mastercard",
    "IST": "stasiun-istora-mandiri",
    "BNH": "stasiun-bendungan-hilir",
    "STB": "stasiun-setiabudi-astra",
    "DKA": "stasiun-mrt-dukuh-atas-bni",
    "BHI": "bundaran-hi-bank-jakarta",
}
CLOCK = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")
WIB = timezone(timedelta(hours=7))
MIN_LINK_SEC, MAX_LINK_SEC = 45, 300  # Matching envelope, not operator running times.


class Departure(NamedTuple):
    station: str
    seconds: int


def seconds(value: str) -> int:
    if not CLOCK.fullmatch(value):
        raise ValueError(f"Invalid departure timestamp: {value!r}")
    h, m, s = map(int, value.split(":"))
    return h * 3600 + m * 60 + s


def stamp(value: int) -> str:
    return f"{value // 3600:02}:{value // 60 % 60:02}:{value % 60:02}"


def departure_list(raw: str) -> list[int]:
    times = [seconds(item.strip()) for item in raw.split(";")]
    if not times or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("Departure times must be strictly increasing and unique")
    return times


def match_departures(rows: list[tuple[str, list[int]]]) -> list[list[Departure]]:
    nodes = [Departure(station, t) for station, times in rows for t in times]
    if len(nodes) != len(set(nodes)):
        raise ValueError("Duplicate station departure")
    next_node: dict[Departure, Departure] = {}
    previous: dict[Departure, Departure] = {}
    for (a, x), (b, y) in zip(rows, rows[1:]):
        candidates = [(Departure(a, t), Departure(b, u)) for t in x for u in y
                      if MIN_LINK_SEC <= u - t <= MAX_LINK_SEC]
        out = Counter(src for src, _ in candidates)
        incoming = Counter(dst for _, dst in candidates)
        if any(n > 1 for n in (*out.values(), *incoming.values())):
            raise ValueError(f"Ambiguous departure linkage {a} -> {b}")
        for src, dst in candidates:
            next_node[src] = dst
            previous[dst] = src
    chains = []
    for start in nodes:
        if start in previous:
            continue
        chain = [start]
        while chain[-1] in next_node:
            chain.append(next_node[chain[-1]])
        chains.append(chain)
    if sum(map(len, chains)) != len(nodes):
        raise ValueError("Departure linkage lost source rows")
    return chains


def audit(snapshot: dict) -> dict:
    if snapshot.get("source") != SOURCE:
        raise ValueError("Unexpected timetable source")
    records = snapshot["stations"]
    by_code = {r["code"]: r for r in records}
    if len(records) != len(STATIONS) or set(by_code) != set(STATIONS):
        raise ValueError("Incomplete or duplicate MRT station coverage")
    for code, slug in STATIONS.items():
        if by_code[code]["slug"] != slug:
            raise ValueError(f"Station slug mismatch: {code}")
    groups = {}
    for day in ("weekdays", "weekends"):
        for suffix, order, direction in (
            ("End", list(STATIONS), "Bundaran HI"),
            ("Start", list(reversed(STATIONS)), "Lebak Bulus"),
        ):
            field = day + suffix
            rows = []
            for code in order[:-1]:
                schedule = by_code[code]["schedule"]
                if schedule.get("end" if suffix == "End" else "start") != direction:
                    raise ValueError(f"Unexpected destination for {code}: {direction}")
                rows.append((code, departure_list(schedule[field])))
            if by_code[order[-1]]["schedule"].get(field):
                raise ValueError(f"Terminal has unexpected outbound timetable: {field}")
            chains = match_departures(rows)
            groups[field] = {
                "departure_count": sum(map(len, chains)),
                "linked_sequences": len(chains),
                "observed_paths": dict(Counter(
                    f"{c[0].station}-{c[-1].station}" for c in chains)),
                "partial_paths": [
                    {"first": [c[0].station, stamp(c[0].seconds)],
                     "last": [c[-1].station, stamp(c[-1].seconds)]}
                    for c in chains if c[0].station != order[0] or c[-1].station != order[-2]
                ],
            }
    return {
        "stations": len(records),
        "groups": groups,
        "departures": sum(g["departure_count"] for g in groups.values()),
        "linked_sequences": sum(g["linked_sequences"] for g in groups.values()),
        "notice": "Regular station departures only; inferred trip linkage, no terminal arrival times "
                  "or verified calendar. Not eligible for production schedule activation.",
    }


def capture(output: Path) -> Path:
    records = []
    for code, slug in STATIONS.items():
        params = [("fields[]", k) for k in ("id", "name", "slug", "object")] + [
            ("filters[field][slug]", "stasiun"), ("filters[slug]", slug),
            ("pagination[limit]", 1), ("sort[]", "id:desc"),
        ]
        # Public read-only endpoint used by the operator's station selector.
        # No credential/session replay, automated retries or parallel requests.
        response = httpx.get(API, params=params, timeout=25)
        response.raise_for_status()
        data = response.json()["data"]
        if len(data) != 1 or data[0]["slug"] != slug:
            raise ValueError(f"Unexpected response for {code}")
        station = data[0]
        records.append({
            "code": code, "slug": slug, "name": station["name"].strip(),
            "source_url": str(response.url),
            "response_sha256": hashlib.sha256(response.content).hexdigest(),
            "schedule": station["object"]["schedule"],
        })
        time.sleep(1.5)
    captured_at = datetime.now(WIB).isoformat()
    snapshot = {"source": SOURCE, "retrieved_at_wib": captured_at, "stations": records}
    audit(snapshot)
    raw = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"mrt-official-{captured_at[:10]}-{hashlib.sha256(raw).hexdigest()[:16]}.json"
    path.write_bytes(raw)
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", action="store_true", help="Fetch public regular timetable once")
    mode.add_argument("--audit", type=Path, help="Inspect a saved snapshot offline")
    parser.add_argument("--output", type=Path, default=Path(".tmp"))
    args = parser.parse_args()
    path = capture(args.output) if args.capture else args.audit
    result = audit(json.loads(path.read_text(encoding="utf-8")))
    print(json.dumps({"snapshot": str(path), **result}, indent=2))


if __name__ == "__main__":
    main()
