"""Download and validate the official PT Transportasi Jakarta GTFS ZIP archive.

Example:
    .\\.venv\\Scripts\\python.exe -m scripts.fetch_transjakarta_gtfs
"""
from __future__ import annotations

import argparse
import hashlib
import os
import urllib.request
from pathlib import Path
from zipfile import BadZipFile, ZipFile

OFFICIAL_TJ_GTFS_URL = "https://gtfs.transjakarta.co.id/files/file_gtfs.zip"
REQUIRED_GTFS_FILES = ("routes.txt", "stops.txt", "trips.txt", "stop_times.txt")


def _row_count(zf: ZipFile, name: str) -> int:
    data = zf.read(name).decode("utf-8-sig")
    lines = data.splitlines()
    return max(0, len(lines) - 1)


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
