"""CLI to load/seed the CCTV provider and camera registry (PostGIS or local JSON fallback)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from backend.cctv_registry import (
    build_jabodetabek_seed,
    import_registry_db,
    parse_registry_payload,
    write_registry_file,
)


def _read_raw_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        import yaml
        data = yaml.safe_load(text) or {}
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Registry file {path} must contain a JSON/YAML object")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed or import JDTrack CCTV registry.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--seed-jabodetabek",
        action="store_true",
        help="Generate illustrative Jabodetabek sample registry across main corridors.",
    )
    group.add_argument(
        "--input",
        type=Path,
        help="Path to an existing JSON or YAML CCTV registry file.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/cctv_registry.json"),
        help="Output path for the normalized local registry JSON/YAML file.",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Explicit PostgreSQL URL to import into PostGIS.",
    )
    parser.add_argument(
        "--import-db",
        action="store_true",
        help="Import into DATABASE_URL from environment when --database-url is omitted.",
    )
    parser.add_argument(
        "--no-db",
        action="store_true",
        help="Force local file mode without connecting to PostGIS.",
    )
    args = parser.parse_args()

    payload = build_jabodetabek_seed() if args.seed_jabodetabek else _read_raw_file(args.input)
    registry = parse_registry_payload(payload)

    write_registry_file(payload, args.output)
    print(
        f"Wrote {len(registry.cameras)} cameras across {len(registry.providers)} providers "
        f"to {args.output}"
    )

    use_snapshots = os.getenv("SIM_USE_SNAPSHOTS") == "1"
    db_url = args.database_url or (os.getenv("DATABASE_URL") if args.import_db else None)
    if not args.no_db and not use_snapshots and db_url:
        import_registry_db(db_url, registry)
        print(f"Imported {len(registry.cameras)} cameras into PostGIS.")
    elif use_snapshots:
        print("SIM_USE_SNAPSHOTS=1 — skipped PostGIS import (local file fallback mode).")


if __name__ == "__main__":
    main()
