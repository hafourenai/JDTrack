"""Runtime timing for the pinned single-clock KCI tables, never the board."""
from math import ceil, isfinite

from backend.schedule import official_kci


def kci_calls(trip, rows, refs, speed_cap=None):
    """Return a private simulation copy. Equal anchors are importer placeholders
    only for the reviewed single-clock source (explicit pairs take priority).
    """
    if not trip.get("kci_row") or not official_kci(trip.get("gapeka_plan") or {}):
        return rows
    calls = [dict(row) for row in rows]
    first = calls[0]
    meta = trip["kci_row"]
    if (trip["route_id"] == "KRL:BOGOR" and trip["train_number"] == "1181"
            and refs[0]["stop_id"] == "KRL:DP" and refs[-1]["stop_id"] == "KRL:JAKK"
            and first["departure_sec"] == first["arrival_sec"] == 25260
            and not first.get("arrival_explicit")
            and not (meta.get("previous_route") or meta.get("previous_train"))):
        first["staging_sec"] = 24600  # parked estimate only, not an arrival
    for i in range(1, len(rows)-1):
        row = calls[i]
        departure = row["departure_sec"]
        if row["arrival_sec"] != departure or row.get("arrival_explicit"):
            continue
        stop = refs[i]["stop_id"]
        distance = refs[i]["stop_dist_m"] - refs[i-1]["stop_dist_m"]
        if not isfinite(distance) or distance <= 0:
            continue
        # Match the simulator's cosine ramps (24 s or >=15% of span).
        cruise = distance / min(26, speed_cap or 26)
        minimum = ceil(max(cruise + 24, cruise / .85))
        budget = departure - rows[i-1]["departure_sec"] - minimum
        if budget < 10:
            continue
        if stop == "KRL:DP" and refs[-1]["stop_id"] == "KRL:JAKK":
            prior = 120
        elif stop in {"KRL:MRI", "KRL:THB", "KRL:DU", "KRL:DP"}:
            prior = 60
        else:
            prior = 30
        row["arrival_sec"] = departure - min(prior, budget)
        row["arrival_model"] = "kci_dwell_v1"
    return calls
