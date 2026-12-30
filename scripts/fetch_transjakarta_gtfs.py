"""Download and validate the official PT Transportasi Jakarta GTFS ZIP archive.

Example:
    .\\.venv\\Scripts\\python.exe -m scripts.fetch_transjakarta_gtfs
"""
from __future__ import annotations

import argparse
import hashlib
import csv
import io
from datetime import date, datetime
import os
import urllib.request
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from backend.schedule import is_schedule_currently_effective, route_metadata

OFFICIAL_TJ_GTFS_URL = "https://gtfs.transjakarta.co.id/files/file_gtfs.zip"
REQUIRED_GTFS_FILES = ("routes.txt", "stops.txt", "trips.txt", "stop_times.txt")


def _row_count(zf: ZipFile, name: str) -> int:
    data = zf.read(name).decode("utf-8-sig")
    lines = data.splitlines()
    return max(0, len(lines) - 1)


def inspect_gtfs_zip(path: Path, reference_date: date, source: dict | None = None) -> dict:
    """Inspect local evidence. Structural completeness alone cannot establish official origin."""
    tables = (*REQUIRED_GTFS_FILES, "agency.txt", "feed_info.txt", "calendar_dates.txt",
              "calendar.txt", "frequencies.txt")
    with path.open("rb") as raw:
        digest = hashlib.file_digest(raw, "sha256").hexdigest()
    with ZipFile(path) as archive:
        names = archive.namelist()
        present = {name: name in names for name in tables}

        def rows(name):
            if present[name]:
                with archive.open(name) as stream, io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as reader:
                    yield from csv.DictReader(reader)

        services = {"active": [], "expired": [], "future": []}
        for row in rows("calendar.txt"):
            start, end = (datetime.strptime(row[k], "%Y%m%d").date() for k in ("start_date", "end_date"))
            if end < start:
                raise ValueError("Reversed GTFS service window")
            bucket = "expired" if end < reference_date else "future" if start > reference_date else "active"
            services[bucket].append(row["service_id"])
        frequency_trips = set()
        frequencies = 0
        for row in rows("frequencies.txt"):
            frequencies += 1
            frequency_trips.add(row["trip_id"])
        frequency_routes = set()
        trip_services = set()
        for row in rows("trips.txt"):
            trip_services.add(row["service_id"])
            if row["trip_id"] in frequency_trips:
                frequency_routes.add(row["route_id"])
        feed = next(rows("feed_info.txt"), {})
        publisher = all(feed.get(field) for field in ("feed_publisher_name", "feed_publisher_url", "feed_lang"))
        today = reference_date.strftime("%Y%m%d")
        feed_current = ((feed.get("feed_start_date") or today) <= today <= (feed.get("feed_end_date") or today))
        complete = (all(present[name] for name in tables if name != "frequencies.txt")
                    and publisher and feed_current and bool(trip_services)
                    and trip_services.issubset(services["active"]) and not services["expired"]
                    and not frequencies and len(names) == len(set(names))
                    and all(next(rows(name), None) for name in ("agency.txt", "routes.txt", "stops.txt", "stop_times.txt")))
        verified = False
        if complete and source is not None:
            meta = route_metadata(source)
            verified = (meta["source_sha256"] == digest
                        and is_schedule_currently_effective(meta, reference_date))
        return {"present": present, "file_count": len(names), "source_sha256": digest,
                "services": services, "frequency_rows": frequencies,
                "frequency_trip_count": len(frequency_trips), "frequency_routes": sorted(frequency_routes),
                "requires_review": not complete,
                "schedule_provenance": "verified_official" if verified else "gtfs_unverified"}


def validate_gtfs_zip(path: Path) -> dict[str, int]:
    """Validate ZIP integrity and presence of required GTFS tables, returning row counts."""
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"GTFS archive missing or empty: {path}")
    try:
        with ZipFile(path, "r") as zf:
            corrupt = zf.testzip()
            if corrupt is not None:
                raise ValueError(f"Corrupt ZIP member: {corrupt}")
            names = set(zf.namelist())
            missing = [f for f in REQUIRED_GTFS_FILES if f not in names]
            if missing:
                raise ValueError(f"Missing required GTFS files: {', '.join(missing)}")
            return {
                name: _row_count(zf, name)
                for name in sorted(names)
                if name.endswith(".txt")
            }
    except BadZipFile as exc:
        raise ValueError(f"Invalid ZIP archive: {path}") from exc


def fetch_gtfs(url: str, output: Path, *, timeout_sec: int = 60) -> tuple[int, str, dict[str, int]]:
    """Fetch GTFS archive atomically via a `.part` temp file and validate its contents."""
    output.parent.mkdir(parents=True, exist_ok=True)
    part_path = output.with_suffix(output.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "JDTrack-GTFS-Fetcher/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise RuntimeError(f"Unexpected HTTP status {status} from {url}")
            raw = resp.read()
        part_path.write_bytes(raw)
        counts = validate_gtfs_zip(part_path)
        os.replace(part_path, output)
    except Exception:
        if part_path.exists():
            part_path.unlink(missing_ok=True)
        raise

    digest = hashlib.sha256(raw).hexdigest()
    return len(raw), digest, counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download and verify official TransJakarta GTFS ZIP."
    )
    parser.add_argument("--url", default=OFFICIAL_TJ_GTFS_URL, help="GTFS ZIP URL")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/real/transjakarta/gtfs.zip"),
        help="Destination path for gtfs.zip",
    )
    args = parser.parse_args()

    size_bytes, sha256, counts = fetch_gtfs(args.url, args.output)
    print(f"Downloaded: {args.output}")
    print(f"Size: {size_bytes:,} bytes ({size_bytes / (1024 * 1024):.2f} MiB)")
    print(f"SHA-256: {sha256}")
    print("Tables:")
    for name, rows in counts.items():
        print(f"  {name}: {rows:,} rows")


if __name__ == "__main__":
    main()
