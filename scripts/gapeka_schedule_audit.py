"""Extract the official Dec 2026 GAPEKA Jawa commuter timetable offline.

The signed PDF is a planned timetable, not proof of which trains run on a day.
Preserve raw time tokens and page references. Do not publish automatic replay.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import re

SOURCE_URL = "https://djka.kemenhub.go.id/uploads/202611/KP%20DJKA%20116%20TAHUN%202026%20GAPEKA%20JAWA.pdf"
SOURCE_SHA256 = "5149c60ca7a739081bf32e13779bd574f89f2e4665fb5e2b1dcda247899710a4"
SOURCE_START = "2026-12-01"
# Printed annex tables, inclusive PDF page numbers; index pages contain headers
# with no station rows and are intentionally ignored.
FIRST_PAGE, LAST_PAGE = 834, 1513
LINES = {"Bogor": "BOGOR", "Cikarang": "CIKARANG", "Rangkasbitung": "RANGKAS",
         "Tangerang": "TANGERANG", "Tanjungpriuk": "TANJUNG_PRIUK", "BST": "BASOETTA"}
HEADER = re.compile(
    r"^\s*(?:\d+\.\s*)?KA\s+(\S+)\s*\(\s*Commuter\s*Line\s*([^)]+)\)"
    r"\s*Lintas\s*Pelayanan\s*([A-Z0-9]+)\s*-\s*([A-Z0-9]+)\s*(.*)$", re.I)
ANY_HEADER = re.compile(r"^\s*(?:\d+\.\s*)?KA\s+\S+\s*\(", re.I)
ROW = re.compile(
    r"^\s*(\d+)\s+(.+?)\s*\(([A-Z0-9]+)\)\s+(\d+|-)\s+(\S+)\s+(\S+)(?:\s+(.*))?\s*$", re.I)
JIS_ROW = re.compile(r"^\s*(\d+)\s+(\d+|-)\s+(\S+)\s+(\S+)\s*$")
CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$")


def row_kind(arr: str, dep: str) -> str:
    if arr == "Berh" and dep == "Sb":
        return "stop_untimed"
    if arr == "Ls" and (dep == "-" or CLOCK.fullmatch(dep)):
        return "pass"
    if ((CLOCK.fullmatch(arr) or arr == "-") and
            (CLOCK.fullmatch(dep) or dep == "-") and (arr != "-" or dep != "-")):
        return "stop_timed"
    raise ValueError(f"Unsupported time tokens: {arr}, {dep}")


def extract_tables(pages):
    """Consume (1-based PDF page number, sorted text). No network."""
    accepted, rejected = {}, []
    current = None

    def finish():
        nonlocal current
        if not current or not current["rows"]:
            current = None
            return
        trip = current
        current = None
        rows = trip["rows"]
        key = trip["line"] + ":" + trip["train_number"]
        problem = None
        if [r["sequence"] for r in rows] != list(range(1, len(rows) + 1)):
            problem = "incomplete row sequence"
        elif len(rows) < 2 or rows[0]["code"] != trip["origin"] or rows[-1]["code"] != trip["destination"]:
            problem = "origin/destination mismatch"
        elif rows[0]["arrival"] != "-" or rows[-1]["departure"] != "-":
            problem = "missing origin or terminal marker"
        elif key in accepted:
            problem = "duplicate timetable"
        if problem:
            rejected.append({"key": key, "page": trip["header_page"], "reason": problem})
        else:
            accepted[key] = trip

    for page, text in pages:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            head = HEADER.match(line)
            if head or ANY_HEADER.match(line):
                finish()
                if head:
                    number, name, origin, dest, note = head.groups()
                    if name in LINES:
                        current = {
                            "train_number": number, "line": LINES[name],
                            "origin": origin, "destination": dest, "header_page": page,
                            "header_note": note, "facultative": bool(re.search(r"F(?:$|-)", number)),
                            "rows": [],
                        }
                continue
            if current is None:
                continue
            match = ROW.match(line)
            if match:
                seq, name, code, speed, arr, dep, note = match.groups()
            elif (i and i+1 < len(lines) and lines[i-1].strip() == "Jakarta International Stadium"
                  and lines[i+1].strip() == "(JIS)" and (jis := JIS_ROW.match(line))):
                seq, speed, arr, dep = jis.groups()
                name, code, note = "Jakarta International Stadium", "JIS", ""
            else:
                continue
            try:
                kind = row_kind(arr, dep)
            except ValueError:
                rejected.append({"key": current["line"] + ":" + current["train_number"],
                                 "page": page, "reason": "unknown time tokens"})
                current = None
                continue
            current["rows"].append({"sequence": int(seq), "station": name, "code": code,
                                    "max_speed_kmh": int(speed) if speed != "-" else None,
                                    "arrival": arr, "departure": dep, "kind": kind,
                                    "remark": note or "", "page": page})
    finish()
    return accepted, rejected


def read_pdf(path: Path):
    import pymupdf
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError("Unexpected PDF SHA-256; review source revision before import")
    with pymupdf.open(stream=raw, filetype="pdf") as document:
        if document.is_repaired or document.page_count != 1887:
            raise ValueError("Incomplete or unexpected official PDF")
        return extract_tables((i+1, document[i].get_text(sort=True))
                              for i in range(FIRST_PAGE-1, LAST_PAGE))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    trips, rejected = read_pdf(args.pdf)
    counts = Counter(t["line"] for t in trips.values())
    timetable = {"schema": "gapeka-planned-v1", "source": SOURCE_URL,
                 "source_sha256": SOURCE_SHA256, "effective_from": SOURCE_START,
                 "retrieved_at": "2026-12-31", "service_calendar_verified": False,
                 "trips": trips, "rejected": rejected}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(timetable, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"line_counts": counts, "rejected": rejected,
                      "timed": sum(r["kind"] == "stop_timed" for t in trips.values() for r in t["rows"]),
                      "untimed": sum(r["kind"] == "stop_untimed" for t in trips.values() for r in t["rows"]),
                      "pass": sum(r["kind"] == "pass" for t in trips.values() for r in t["rows"]),
                      "output": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
