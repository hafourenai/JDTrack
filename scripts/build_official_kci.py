"""Build an offline KCI bundle from the reviewed JDTrack geometry and dated boards."""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from backend.api.openkrl import load_kci_snapshot_board
from backend.schedule import GAPEKA_PLANNED, KCI_LABEL, KCI_SHA, KCI_URI, audited_schedule_data
from backend.workers.transit_simulator import ScheduleIndex, load_snapshots
from scripts.build_static_transit import write_snapshots

SOURCE = Path("data/official/kci-2026.json")
# SKB 1205/2026, 3/2026, 2/2026, p. 4. See docs/official-kci.md.
REVIEW_START = date(2027, 1, 2)
REVIEW_END = date(2027, 1, 7)
NATIONAL_HOLIDAYS = {date(2027, 1, 5): "Isra Mikraj"}

ALIASES = dict(TLM="MTM", SUDB="BNC", CC="CCY", GRG="GGL", THI="TTI",
               **{"BOGOR":"BOO", "DEPOK BARU":"DPB", "MANGGARAI":"MRI",
                  "BNI CITY":"BNC", "DURI":"DU", "RAWA BUAYA":"RW",
                  "BATU CEPER":"BPR", "BANDARA SOEKARNO-HATTA":"BST"})


def codes(t):
    return ["KRL:"+ALIASES.get(s["station"], s["station"]) for s in t["stops"] if s["time"]]


def matches(t, patterns):
    wanted = codes(t)
    for p in patterns:
        if p["route_id"] != "KRL:"+t["line"]:
            continue
        refs = p["stops"]
        selected = []
        for ref in refs:
            if ref["stop_id"] == wanted[len(selected)]:
                selected.append(ref)
                if len(selected) == len(wanted):
                    yield p, selected
                    break
            elif selected and ref["stop_id"] not in {"KRL:PSE","KRL:JIS","KRL:KAT","KRL:GMR"}:
                break


def read_rows(path=SOURCE):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != KCI_SHA:
        raise ValueError("Unreviewed timetable")
    doc = json.loads(raw)
    rows = doc["trips"]
    if Counter(t["line"] for t in rows) != doc["counts_by_line"] or len(rows) != 1257:
        raise ValueError("Incomplete timetable")
    by_id = {t["train_numbers"][0]: t for t in rows}
    if len(by_id) != len(rows):
        raise ValueError("Duplicate train")
    links = {"5747":"2124", "2115":"5776"}
    for t in rows:
        previous = -1
        for s in t["stops"]:
            sec = s["service_seconds"]
            if s["stop_type"] == "pass_through" and sec is None and s["time"] is None:
                continue
            h, m = map(int, s["time"].split(":"))
            if sec <= previous or sec % 86400 != (h % 24)*3600 + m*60:
                raise ValueError(t["train_numbers"])
            previous = sec
        if t["remarks"] == "Full Racket" and len(t["train_numbers"]) == 2:
            first, second = t["train_numbers"]
            links[first] = second
    if len(links) != 91:
        raise ValueError("Incomplete links")
    for a, b in links.items():
        left, right = by_id[a], by_id[b]
        delta = right["stops"][0]["service_seconds"] - left["stops"][-1]["service_seconds"]
        if left["remarks"] == "Full Racket" and (codes(left)[-1] != "KRL:KPB"
                or right["remarks"] != "Full Racket" or left["calendar"] != right["calendar"]):
            raise ValueError("Invalid loop")
        if not 0 <= delta <= 1200 or codes(left)[-1] != codes(right)[0]:
            raise ValueError((a,b))
        left["continuation_route"] = "KRL:"+right["line"]
        right["previous_route"] = "KRL:"+left["line"]
        left["continues_as"] = b
        right["previous_train"] = a
    return rows


def build(base, start, end, holidays):
    if start < date(2027,1,2) or not 0 <= (end-start).days <= 31:
        raise ValueError("Invalid review window")
    if any(not start <= day <= end for day in holidays):
        raise ValueError("Holiday outside review window")
    data = {**base, "schedule_audit":"trusted_only", "patterns":list(base["patterns"])}
    # Replace the older plan for these routes in this separate bundle only.
    reviewed = {day for day in NATIONAL_HOLIDAYS if start <= day <= end}
    supplied = {day for day in holidays if REVIEW_START <= day <= REVIEW_END}
    if reviewed != supplied:
        raise ValueError("National holidays conflict with reviewed KCI calendar")
    rows = read_rows()
    covered = {"KRL:"+t["line"] for t in rows if t["line"] != "MERAK"}
    removed = {t["trip_id"] for t in base["trips"] if "gapeka_plan" in t and t["route_id"] in covered}
    for key in ("trips", "stop_times"):
        data[key] = [t for t in base[key] if t["trip_id"] not in removed]
    names = {s["stop_id"]:s["name"] for s in base["stops"]}
    patterns = {}
    for t in rows:
        if t["line"] == "MERAK":
            continue  # Separate corridor, absent from reviewed geometry.
        number = "/".join(t["train_numbers"])
        route = "KRL:"+t["line"]
        tid = "gapeka:"+t["line"]+":"+number
        found = list(matches(t, base["patterns"]))
        if not found:
            raise ValueError(("No directed path",tid))
        p, refs = min(found, key=lambda item:len(item[0]["stops"]))
        times = [s["service_seconds"] for s in t["stops"] if s["time"]]
        if number in ("5701", "5004"):
            refs, times = refs[1:], times[1:]
            if refs[0]["stop_id"] != {"5701":"KRL:SUD","5004":"KRL:MTR"}[number]:
                raise ValueError("Boarding origin")
        if any(a["stop_dist_m"] >= b["stop_dist_m"] for a,b in zip(refs,refs[1:])):
            raise ValueError(("Invalid geometry",tid))
        key = (route, tuple(s["stop_id"] for s in refs))
        if key not in patterns:
            pid = "official-kci:"+str(len(patterns))
            patterns[key] = pid
            data["patterns"].append({**p, "pattern_id":pid,
                "stops":[{**s,"stop_seq":i,"dwell_sec":0} for i,s in enumerate(refs)]})
        restricted = t["calendar"] == "weekday_except_national_holidays"
        plan = dict(schedule_provenance=GAPEKA_PLANNED, source_label=KCI_LABEL,
                    source_url=KCI_URI, source_sha256=KCI_SHA, source_retrieved_at="2027-01-02",
                    source_effective_from=start.isoformat(), source_effective_until=end.isoformat(),
                    excluded_service_dates=sorted(map(str,holidays)) if restricted else [],
                    attribution="KAI Commuter", license=None)
        data["trips"].append(dict(trip_id=tid, route_id=route, train_number=number,
            pattern_id=patterns[key], service_mask=31 if restricted else 127,
            start_sec=times[0], end_sec=times[-1], headsign=names[refs[-1]["stop_id"]],
            gapeka_plan=plan, car_count_verified=False,
            kci_row={k:v for k,v in t.items() if k != "stops"}))
        data["stop_times"].extend(dict(trip_id=tid,stop_seq=i,arrival_sec=s,departure_sec=s)
                                  for i,s in enumerate(times))
    for key, field in (("trips","trip_id"),("patterns","pattern_id")):
        if len({x[field] for x in data[key]}) != len(data[key]):
            raise ValueError("Duplicate "+field)
    if audited_schedule_data(data) != data or len(ScheduleIndex(data,trusted_only=True).templates) != len(data["trips"]):
        raise ValueError("Rejected schedule")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--start",type=date.fromisoformat,required=True)
    parser.add_argument("--end",type=date.fromisoformat,required=True)
    parser.add_argument("--holidays",type=date.fromisoformat,nargs="*",required=True,
                        help="All reviewed national holidays in window. Supply empty only if none.")
    args = parser.parse_args()
    if args.output.exists() or args.base.resolve() in args.output.resolve().parents:
        parser.error("Choose a fresh destination outside the base")
    base = load_snapshots(str(args.base))
    board = load_kci_snapshot_board(args.base)
    if board:
        base["kci_departures"] = board
    data = build(base,args.start,args.end,set(args.holidays))
    args.output.mkdir(parents=True,exist_ok=False)
    print(write_snapshots(data,args.output,compress_brotli=False))
    print("1243 official rows. 14 Merak rows excluded pending separate geometry.")


if __name__ == "__main__":
    main()
