"""Import public KCI timetable responses from user-exported, sanitized HAR files.

Offline only: no browser control, credentials, requests, or session replay.
Usage: python scripts/capture_krl_har.py path/to/export.har [more.har ...]
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

WIB = timezone(timedelta(hours=7))
ROOT = Path(__file__).resolve().parents[1]
HOSTS = {"kci.id", "www.kci.id"}
FIELDS = {
    "stations": ("sta_id", "sta_name", "group_wil", "fg_enable"),
    "schedules": ("train_id", "ka_name", "route_name", "dest", "time_est", "color", "dest_time"),
    "train-schedule": ("train_id", "ka_name", "station_id", "station_name", "time_est", "transit_station", "color", "transit"),
}
ID = re.compile(r"^[A-Za-z0-9_/-]{1,32}$")
CLOCK = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def clock(value):
    if not isinstance(value, str) or not CLOCK.fullmatch(value):
        raise ValueError("invalid time")
    return value if len(value) == 8 else value + ":00"


def field(row, name):
    value = row.get(name)
    if name in ("group_wil", "fg_enable"):
        if type(value) is not int or (name == "fg_enable" and value not in (0, 1)):
            raise ValueError("invalid station metadata")
    elif name == "transit_station":
        if type(value) is not bool:
            raise ValueError("invalid transit flag")
    elif name == "transit":
        if not (isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) and len(v) <= 256 for v in value))):
            raise ValueError("invalid transit")
    elif name in ("time_est", "dest_time"):
        return clock(value)
    elif not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("invalid schedule field")
    if name in ("train_id", "station_id", "sta_id") and not ID.fullmatch(value):
        raise ValueError("invalid identifier")
    return value


def extract(entry):
    request = entry.get("request", {})
    url = urlsplit(request.get("url", ""))
    endpoint = url.path.rstrip("/").removeprefix("/api/krl/")
    if url.scheme != "https" or url.hostname not in HOSTS or url.username or url.password or endpoint not in FIELDS or not url.path.startswith("/api/krl/"):
        return None
    if request.get("method") != "GET":
        return None
    response = entry.get("response", {})
    if response.get("status") != 200:
        raise ValueError("HTTP response not successful")
    query = parse_qs(url.query)
    def param(name):
        values = query.get(name, [])
        if len(values) != 1:
            raise ValueError("missing or ambiguous query parameter")
        return values[0]
    if endpoint == "stations":
        key = ("stations",)
    elif endpoint == "schedules":
        station = param("stationid").upper()
        if not ID.fullmatch(station):
            raise ValueError("invalid station identifier")
        start, end = clock(param("timefrom")), clock(param("timeto"))
        if end < start:
            raise ValueError("overnight window must be captured separately")
        key = ("schedules", station, start, end)
    else:
        train = param("trainid").upper()
        if not ID.fullmatch(train):
            raise ValueError("invalid train identifier")
        key = ("train-schedule", train)
    content = response.get("content", {})
    body = content.get("text")
    if not isinstance(body, str):
        raise ValueError("response body missing; re-export HAR with content")
    if content.get("encoding") == "base64":
        body = base64.b64decode(body, validate=True).decode("utf-8-sig")
    parsed = json.loads(body)
    if not isinstance(parsed, dict) or parsed.get("status") != 200 or not isinstance(parsed.get("data"), list):
        raise ValueError("unexpected KCI response schema")
    rows = [{name: field(row, name) for name in FIELDS[endpoint]} for row in parsed["data"]]
    if endpoint == "train-schedule" and (len(rows) < 2 or any(row["train_id"].upper() != key[1] for row in rows)):
        raise ValueError("incomplete or mismatched itinerary")
    stamp = datetime.fromisoformat(entry["startedDateTime"].replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timestamp has no timezone")
    return key, stamp.astimezone(WIB), rows


def snapshot_records(snapshot):
    """Revalidate a previously sanitized local snapshot, retaining only allowed data."""
    if snapshot.get("schema_version") != 1 or snapshot.get("timezone") != "Asia/Jakarta":
        raise ValueError("unsupported base snapshot")
    for day, data in snapshot["records_by_capture_date"].items():
        def record(key, entry):
            stamp = datetime.fromisoformat(entry["captured_at"])
            if stamp.tzinfo is None or stamp.astimezone(WIB).date().isoformat() != day:
                raise ValueError("base capture date mismatch")
            endpoint = key[0]
            rows = [{name: field(row, name) for name in FIELDS[endpoint]} for row in entry["rows"]]
            if endpoint == "train-schedule" and (len(rows) < 2 or any(row["train_id"].upper() != key[1] for row in rows)):
                raise ValueError("incomplete or mismatched base itinerary")
            return (day, *key), (stamp, rows)
        if data["stations"] is not None:
            yield record(("stations",), data["stations"])
        for board in data["boards"]:
            station = board["station_id"].upper()
            start, end = clock(board["time_from"]), clock(board["time_to"])
            if not ID.fullmatch(station) or end < start:
                raise ValueError("invalid base station board")
            yield record(("schedules", station, start, end), board)
        for train, itinerary in data["itineraries"].items():
            if not ID.fullmatch(train) or train != train.upper():
                raise ValueError("invalid base train identifier")
            yield record(("train-schedule", train), itinerary)


def collect(documents, base_snapshots=()):
    records = {}
    conflicts = set()
    counts = {"ignored": 0, "rejected": 0, "duplicates": 0, "conflicts": 0}

    def add(key, value):
        prior = records.get(key)
        if prior is not None:
            same = canonical(prior[1]) == canonical(value[1])
            counts["duplicates" if same else "conflicts"] += 1
            if not same:
                conflicts.add(key)
            return
        records[key] = value

    # Base records are considered first, in the user's supplied order.
    # Identical keys never replace the existing capture; disagreements are reported.
    for snapshot in base_snapshots:
        for key, value in snapshot_records(snapshot):
            add(key, value)
    for doc in documents:
        for entry in doc["log"]["entries"]:
            try:
                item = extract(entry)
            except (ValueError, TypeError, KeyError, AttributeError):
                counts["rejected"] += 1
                continue
            if item is None:
                counts["ignored"] += 1
                continue
            key, stamp, rows = item
            day_key = (stamp.date().isoformat(), *key)
            add(day_key, (stamp, rows))
    if not records:
        raise ValueError("No valid public KCI timetable responses found.")
    days = {}
    for (date, endpoint, *args), (stamp, rows) in sorted(records.items()):
        day = days.setdefault(date, {"stations": None, "boards": [], "itineraries": {}, "observed_at": []})
        day["observed_at"].append(stamp.isoformat())
        data = {"captured_at": stamp.isoformat(), "rows": rows}
        if endpoint == "stations":
            day["stations"] = data
        elif endpoint == "schedules":
            day["boards"].append({"station_id": args[0], "time_from": args[1], "time_to": args[2], **data})
        else:
            day["itineraries"][args[0]] = data
    for date, day in days.items():
        day["observed_at"] = sorted(set(day["observed_at"]))
        boards = day["boards"]
        full = {b["station_id"] for b in boards if b["time_from"] == "00:00:00" and b["time_to"] >= "23:59:00"}
        expected = None
        if day["stations"] is not None:
            expected = {r["sta_id"].upper() for r in day["stations"]["rows"] if r["fg_enable"] == 1 and r["group_wil"] == 0}
        trains = {r["train_id"].upper() for b in boards for r in b["rows"]}
        day["coverage"] = {
            "status": "unverified",
            "stations_observed": len({b["station_id"] for b in boards}),
            "full_day_station_ids": sorted(full),
            "missing_full_day_jabodetabek_stations": sorted(expected - full) if expected is not None else None,
            "train_ids_observed": len(trains),
            "itineraries_captured": len(day["itineraries"]),
            "itineraries_by_line": dict(sorted(Counter(
                v["rows"][0]["ka_name"] for v in day["itineraries"].values()
            ).items())),
            "missing_train_itineraries": sorted(trains - day["itineraries"].keys()),
        }
    return {"schema_version": 1, "source": "KCI public timetable (manual HAR export)", "source_url": "https://www.kci.id/", "timezone": "Asia/Jakarta", "records_by_capture_date": days, "import_stats": counts, "conflict_keys": [list(k) for k in sorted(conflicts)], "notice": "Capture date is not an operator-certified service date. Review coverage, holidays, conflicts and source rights before publishing."}


def selftest():
    row = dict(train_id="123", ka_name="COMMUTER LINE", route_name="A-B", dest="B", time_est="08:00:00", color="#123456", dest_time="08:10:00", secret="must-not-copy")
    def entry(host, path, data, *, status=200, time="2026-12-31T01:00:00Z", encoding=False):
        body = json.dumps({"status": 200, "data": data})
        content = {"text": base64.b64encode(body.encode()).decode() if encoding else body}
        if encoding:
            content["encoding"] = "base64"
        return {"startedDateTime": time, "request": {"url": "https://" + host + path, "method": "GET", "headers": [{"name": "Authorization", "value": "private-token"}]}, "response": {"status": status, "content": content}}
    path = "/api/krl/schedules?stationid=A&timefrom=00:00&timeto=23:59"
    valid = entry("www.kci.id", path, [row], encoding=True)
    result = collect([{"log": {"entries": [valid, valid, entry("evil.example", path, [row]), entry("www.kci.id", path, [row], status=403)]}}])
    day = result["records_by_capture_date"]["2026-12-31"]
    assert day["coverage"]["full_day_station_ids"] == ["A"]
    assert day["coverage"]["missing_train_itineraries"] == ["123"]
    assert result["import_stats"] == {"ignored": 1, "rejected": 1, "duplicates": 1, "conflicts": 0}
    assert "private-token" not in canonical(result) and "must-not-copy" not in canonical(result)
    print("Self-test passed (offline synthetic HAR).")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("har", nargs="*", type=Path)
    parser.add_argument("--base-snapshot", action="append", default=[], type=Path,
                        help="Preserve existing sanitized snapshot records; can be repeated")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data" / "openkrl" / "manual_snapshots")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        selftest()
        return
    if not args.har:
        parser.error("Provide one or more sanitized HAR exports.")
    try:
        result = collect((json.loads(p.read_text(encoding="utf-8-sig")) for p in args.har),
                         (json.loads(p.read_text(encoding="utf-8-sig")) for p in args.base_snapshot))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(f"Import failed: {type(exc).__name__}. Verify that the HAR contains successful KCI timetable response bodies.")
    for date, day in result["records_by_capture_date"].items():
        print(date, json.dumps(day["coverage"], ensure_ascii=False))
    print("Import stats:", result["import_stats"])
    if result["conflict_keys"]:
        print("Conflicting captures kept unchanged; review before publishing:",
              json.dumps(result["conflict_keys"], ensure_ascii=False))
    if args.dry_run:
        return
    payload = (canonical(result) + "\n").encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:16]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    first = min(result["records_by_capture_date"])
    target = args.output_dir / f"kci-{first}-{digest}.json"
    try:
        with target.open("xb") as stream:
            stream.write(payload)
    except FileExistsError:
        if target.read_bytes() != payload:
            raise
    print("Saved:", target)


if __name__ == "__main__":
    main()
