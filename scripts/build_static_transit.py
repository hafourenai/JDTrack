"""Build versioned snapshots from a small illustrative seed or a local GTFS zip."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from backend.geometry import (Coord, build_cumulative_distances, haversine_m,
                              locate_stop, project_distance_m)

Data = dict[str, Any]


def pattern(pid: str, rid: str, coords: list[Coord], stops: list[Data], direction: int = 0) -> Data:
    cum = build_cumulative_distances(coords)
    return {"pattern_id": pid, "route_id": rid, "direction_id": direction,
            "coords": coords, "cum_dist_m": cum, "total_length_m": cum[-1],
            "stops": [{"stop_seq": i, "stop_id": s["stop_id"],
                       "stop_dist_m": locate_stop(coords, cum, (s["lon"], s["lat"])),
                       "dwell_sec": s["default_dwell_s"]} for i, s in enumerate(stops)]}


def map_corridors(p: Data, corridors: list[Data]) -> list[Data]:
    """Map corridor endpoints to pattern distance; omit distant corridors."""
    coords, cum = p["coords"], p["cum_dist_m"]
    result = []
    for c in corridors:
        a, b = c["coords"][0], c["coords"][-1]
        start, end = sorted((project_distance_m(coords, cum, a), project_distance_m(coords, cum, b)))
        # Check proximity to actual pattern segments, not just projected distance.
        from backend.geometry import interpolate_on_pattern
        x, y, _ = interpolate_on_pattern(coords, cum, project_distance_m(coords, cum, a))
        u, v, _ = interpolate_on_pattern(coords, cum, project_distance_m(coords, cum, b))
        if end - start > 1 and max(haversine_m(a, (x, y)), haversine_m(b, (u, v))) < 500:
            result.append({"pattern_id": p["pattern_id"], "start_dist_m": start,
                           "end_dist_m": end, "corridor_id": c["corridor_id"]})
    return result


def seed_jabodetabek() -> Data:
    # Illustrative geometry and schedules, not official service data.
    definitions = [
        ("MRT", "MRT", "Lebak Bulus – Bundaran HI", "rail", 0.0, "#2563EB",
         [("Lebak Bulus", 106.7760, -6.2890), ("Fatmawati", 106.7985, -6.2940),
          ("Blok M", 106.7990, -6.2440), ("Bundaran HI", 106.8230, -6.1940)], 1800),
        ("TJ1", "1", "Blok M – Kota", "brt", 0.4, "#DC2626",
         [("Blok M", 106.7990, -6.2440), ("Bendungan Hilir", 106.8180, -6.2140),
          ("Bundaran HI", 106.8230, -6.1940), ("Kota", 106.8140, -6.1370)], 2400),
        ("DP", "D1", "Margonda – UI", "mixed", 0.9, "#16A34A",
         [("Terminal Depok", 106.8180, -6.4020), ("Margonda", 106.8290, -6.3770),
          ("Pondok Cina", 106.8310, -6.3700), ("UI", 106.8290, -6.3620)], 1800),
    ]
    routes, stops, patterns, trips, times = [], [], [], [], []
    for rid, short, long, mode, weight, color, points, duration in definitions:
        routes.append(dict(route_id=rid, operator_code=rid, short_name=short, long_name=long,
                           mode_category=mode, traffic_weight=weight, color_hex=color))
        ps = []
        for i, (name, lon, lat) in enumerate(points):
            s = dict(stop_id=f"{rid}:s{i}", name=name, lon=lon, lat=lat, default_dwell_s=20)
            stops.append(s)
            ps.append(s)
        p = pattern(f"{rid}:p0", rid, [(s["lon"], s["lat"]) for s in ps], ps)
        patterns.append(p)
        for start in range(5 * 3600, 23 * 3600, 1800):
            tid = f"{rid}:{start}"
            trips.append(dict(trip_id=tid, route_id=rid, pattern_id=p["pattern_id"],
                              service_mask=127, start_sec=start, end_sec=start + duration))
            for s in p["stops"]:
                sec = start + round(duration * s["stop_dist_m"] / p["total_length_m"])
                times.append(dict(trip_id=tid, stop_seq=s["stop_seq"], arrival_sec=sec,
                                  departure_sec=sec + (20 if 0 < s["stop_seq"] < len(ps)-1 else 0)))
    corridors = []
    for i, (a, b) in enumerate([
        ((106.818, -6.214), (106.823, -6.194)),
        ((106.823, -6.194), (106.814, -6.137)),
        ((106.818, -6.402), (106.829, -6.377)),
        ((106.831, -6.370), (106.829, -6.362)),
    ]):
        profile = [8.0 if 6 <= h < 10 or 16 <= h < 20 else 12.0 for h in range(24)]
        corridors.append(dict(corridor_id=f"C{i}", name=f"Sample corridor {i}",
                              zone="Jabodetabek", coords=[a, b], freeflow_speed_mps=15.0,
                              typical_speed_mps=profile))
    maps = [m for p in patterns for m in map_corridors(p, corridors)]
    return dict(routes=routes, stops=stops, patterns=patterns, trips=trips,
                stop_times=times, corridors=corridors, corridor_map=maps)


def read_gtfs(path: Path) -> Data:
    """Read local GTFS. Weekly calendars only; reject exceptions rather than silently ignore them."""
    with ZipFile(path) as z:
        def rows(name: str) -> list[dict[str, str]]:
            if name not in z.namelist():
                return []
            return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))
        if rows("calendar_dates.txt"):
            raise ValueError("calendar_dates exceptions require a date-aware importer")
        calendars = {r["service_id"]: sum(int(r[d]) << i for i, d in enumerate(
            ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")))
            for r in rows("calendar.txt")}
        if not calendars:
            raise ValueError("GTFS calendar.txt with weekly service is required")
        routes = [dict(route_id=r["route_id"], operator_code=r.get("agency_id") or "GTFS",
                       short_name=r.get("route_short_name") or r["route_id"],
                       long_name=r.get("route_long_name") or r["route_id"],
                       mode_category="rail" if r["route_type"] in ("0", "1", "2") else "mixed",
                       traffic_weight=0.0 if r["route_type"] in ("0", "1", "2") else 0.9,
                       color_hex="#"+(r.get("route_color") or "64748B"))
                  for r in rows("routes.txt")]
        stops = [dict(stop_id=r["stop_id"], name=r["stop_name"], lon=float(r["stop_lon"]),
                      lat=float(r["stop_lat"]), default_dwell_s=20) for r in rows("stops.txt")]
        stop_by_id = {s["stop_id"]: s for s in stops}
        grouped: dict[str, list[dict[str, str]]] = {}
        for r in rows("stop_times.txt"):
            grouped.setdefault(r["trip_id"], []).append(r)
        shapes: dict[str, list[dict[str, str]]] = {}
        for r in rows("shapes.txt"):
            shapes.setdefault(r["shape_id"], []).append(r)
        patterns, trips, times = [], [], []
        signatures: dict[tuple[Any, ...], str] = {}

        def seconds(value: str) -> int:
            h, m, s = map(int, value.split(":"))
            return h * 3600 + m * 60 + s

        for t in rows("trips.txt"):
            mask = calendars.get(t["service_id"], 0)
            if not mask:
                continue
            st = sorted(grouped.get(t["trip_id"], []), key=lambda r: int(r["stop_sequence"]))
            if len(st) < 2:
                continue
            ss = [stop_by_id[r["stop_id"]] for r in st]
            sig = (t["route_id"], t.get("direction_id") or "0", t.get("shape_id", ""),
                   tuple(s["stop_id"] for s in ss))
            if sig not in signatures:
                pid = f"gtfs:p{len(patterns)}"
                shape = sorted(shapes.get(t.get("shape_id", ""), []),
                               key=lambda r: int(r["shape_pt_sequence"]))
                coords = [(float(r["shape_pt_lon"]), float(r["shape_pt_lat"])) for r in shape]
                if len(coords) < 2:
                    coords = [(s["lon"], s["lat"]) for s in ss]
                patterns.append(pattern(pid, t["route_id"], coords, ss, int(sig[1])))
                signatures[sig] = pid
            tid = t["trip_id"]
            trips.append(dict(trip_id=tid, route_id=t["route_id"], pattern_id=signatures[sig],
                              service_mask=mask, start_sec=seconds(st[0]["departure_time"]),
                              end_sec=seconds(st[-1]["arrival_time"])))
            times.extend(dict(trip_id=tid, stop_seq=i, arrival_sec=seconds(r["arrival_time"]),
                              departure_sec=seconds(r["departure_time"])) for i, r in enumerate(st))
    return dict(routes=routes, stops=stops, patterns=patterns, trips=trips,
                stop_times=times, corridors=[], corridor_map=[])


def write_snapshots(data: Data, out: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    version = hashlib.sha256(encoded).hexdigest()[:16]
    groups = {"core": {"routes": data["routes"], "stops": data["stops"]},
              "patterns": {"patterns": data["patterns"]},
              "rest": {k: data[k] for k in ("trips", "stop_times", "corridors", "corridor_map")}}
    files = {}
    for name, obj in groups.items():
        filename = f"{name}-{version}.json"
        payload = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        (out / filename).write_bytes(payload)
        (out / (filename + ".gz")).write_bytes(gzip.compress(payload, mtime=0))
        try:
            import brotli
        except ImportError:
            pass
        else:
            (out / (filename + ".br")).write_bytes(brotli.compress(payload))
        files[name] = filename
    (out / "manifest.json").write_text(json.dumps({"version": version, "files": files}), encoding="utf-8")
    return version


def locate_with_postgis(data: Data, url: str) -> None:
    """Reproject stops using PostGIS when importing into a database."""
    import psycopg
    stops = {s["stop_id"]: s for s in data["stops"]}
    with psycopg.connect(url) as conn:
        for p in data["patterns"]:
            for s in p["stops"]:
                stop = stops[s["stop_id"]]
                s["stop_dist_m"] = locate_stop(p["coords"], p["cum_dist_m"],
                                               (stop["lon"], stop["lat"]), conn)


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--seed-jabodetabek", action="store_true")
    group.add_argument("--gtfs-zip", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/static"))
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    args = parser.parse_args()
    data = read_gtfs(args.gtfs_zip) if args.gtfs_zip else seed_jabodetabek()
    if args.database_url:
        locate_with_postgis(data, args.database_url)
        from backend.database import import_data
        import_data(args.database_url, data)
    version = write_snapshots(data, args.output)
    print(f"Snapshot {version}: {args.output}")


if __name__ == "__main__":
    main()
