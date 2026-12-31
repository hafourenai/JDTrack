"""Build the compact KRL departure bundle from Open-KRL capture JSON only."""
import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINES = {
    "bogor": "COMMUTER LINE BOGOR",
    "cikarang": "COMMUTER LINE CIKARANG",
    "rangkasbitung": "COMMUTER LINE RANGKASBITUNG",
    "tangerang": "COMMUTER LINE TANGERANG",
}
ALIASES = {"MTM": "TLM", "BNC": "SUDB", "CCY": "CC", "TTI": "THI"}
UPSTREAM_SHA = "2055d818a9303e812638fb94788de7dfa3820787"
TIME = re.compile(r"^(\d{2}):(\d{2}):(\d{2})$")


def canonical(value):
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def service_seconds(value):
    match = TIME.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid time: {value!r}")
    hour, minute, second = map(int, match.groups())
    if hour > 23 or minute > 59 or second > 59:
        raise ValueError(f"Invalid time: {value!r}")
    seconds = hour * 3600 + minute * 60 + second
    return seconds + (86400 if seconds < 3 * 3600 + 30 * 60 else 0)


def build(source, output):
    raw = source / "data" / "raw" / "2"
    captures = {}
    for manifest_path in (raw / "captures").glob("*/manifest.json"):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest["status"] != "complete" or manifest["day_type"] not in ("weekday", "saturday", "sunday"):
            continue
        day_type = manifest["day_type"]
        if day_type not in captures or manifest["snapshot_date"] > captures[day_type]["snapshot_date"]:
            captures[day_type] = {**manifest, "path": manifest_path.parent}
    if "weekday" not in captures or "sunday" not in captures:
        raise ValueError("Open-KRL weekday and Sunday captures are required")

    catalog = json.loads((captures["weekday"]["path"] / "stations.json").read_text(encoding="utf-8"))["data"]
    known = {row["sta_id"] for row in catalog}
    names = {canonical(row["sta_name"]): row["sta_id"] for row in catalog}
    result = {"metadata": {
        "source": "open-krl/pipeline", "upstream_sha": UPSTREAM_SHA, "license": "CC-BY 4.0",
        "osm_license": "ODbL", "timezone": "Asia/Jakarta",
        "captures": {day: captures[day]["snapshot_date"] if day in captures else None
                     for day in ("weekday", "saturday", "sunday")},
        "unaffiliated_notice": "Open-KRL dan JDTrack tidak berafiliasi dengan KAI Commuter.",
    }, "lines": {}}
    for line, expected in LINES.items():
        with (ROOT / "data" / "real" / f"krl-{line}" / "stops.csv").open(newline="", encoding="utf-8") as stream:
            stops = list(csv.DictReader(stream))
        stations = {}
        for stop in stops:
            code = stop["stop_id"]
            upstream = ALIASES.get(code, code)
            available = upstream in known
            departures = {}
            for day, capture in captures.items():
                board = capture["path"] / "boards" / f"{upstream}.json"
                rows = json.loads(board.read_text(encoding="utf-8"))["data"] if available and board.is_file() else []
                seen = set()
                selected = []
                for row in rows:
                    if row.get("ka_name") != expected:
                        continue
                    destination = row.get("dest")
                    route = row.get("route_name")
                    train = row.get("train_id")
                    stamp = row.get("time_est")
                    if not all(isinstance(x, str) and x.strip() for x in (destination, route, train, stamp)):
                        continue
                    if canonical(route.split("-")[-1]) != canonical(destination):
                        continue
                    if names.get(canonical(destination)) == upstream or canonical(destination) in (canonical(stop["name"]), upstream):
                        continue
                    seconds = service_seconds(stamp)
                    key = (train, seconds, destination)
                    if key in seen:
                        continue
                    seen.add(key)
                    selected.append({"line": line, "time": stamp, "service_seconds": seconds, "train_id": train,
                                     "dest": destination, "route": route})
                departures[day] = sorted(selected, key=lambda row: (row["service_seconds"], row["train_id"]))
            stations[code] = {"name": stop["name"], "openkrl_station_id": upstream if available else None,
                              "departures": departures}
        result["lines"][line] = stations
    output.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    output.write_bytes(content)
    return len(content), hashlib.sha256(content).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path(r"D:\jdtrack-sources\open-krl-pipeline"))
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "openkrl" / "schedule.json")
    args = parser.parse_args()
    print(build(args.source, args.output))
