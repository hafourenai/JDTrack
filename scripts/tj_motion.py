"""Export relative TJ movement anchors only. Never create rail scheduler events."""
from collections import Counter
import re


def clock(value):
    if not re.fullmatch(r"[0-9]{1,2}:[0-5][0-9]:[0-5][0-9]", value or ""):
        raise ValueError("missing or invalid clock")
    h, m, s = map(int, value.split(":"))
    return h * 3600 + m * 60 + s


def anchors(pattern, rows):
    ordered = sorted(rows, key=lambda s: int(s["stop_sequence"]))
    refs = pattern["stops"]
    if len(refs) < 2 or [s["stop_id"] for s in refs] != ["TJ:"+r["stop_id"] for r in ordered]:
        raise ValueError("missing stop times")
    base = clock(ordered[0]["departure_time"])
    result = []
    for i, (row, ref) in enumerate(zip(ordered, refs)):
        arrival = clock(row["arrival_time"]) - base
        departure = clock(row["departure_time"]) - base
        if arrival > departure or (i and arrival <= result[-1][1]):
            raise ValueError("clock order")
        if i:
            length = ref["stop_dist_m"] - refs[i-1]["stop_dist_m"]
            if not length > 0:
                raise ValueError("coincident stops")
            # Peak after easing is at most 1/0.9 times the segment mean.
            if length > 20 * (arrival - result[-1][1]):
                raise ValueError("speed")
        result.append([arrival if i else 0, departure])
    if result[-1][0] > 86400:
        raise ValueError("duration")
    return result


def add_motion(overlay, times):
    def key(p):
        return p["route_id"], tuple(s["stop_id"] for s in p["stops"])

    counts = Counter(key(p) for p in overlay["patterns"])
    rejected = {}
    for pattern in overlay["patterns"]:
        tid = pattern["pattern_id"].removeprefix("TJ:static:")
        if counts[key(pattern)] > 1:
            rejected[tid] = "ambiguous parallel windows"
            continue
        try:
            pattern["tj_offsets"] = anchors(pattern, times.get(tid, []))
        except ValueError as exc:
            rejected[tid] = str(exc)
    return rejected
