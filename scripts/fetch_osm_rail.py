"""Fetch real rail tracks & stations from OpenStreetMap (Overpass) and stitch a continuous line.

Offline usage (no network):
    python -m scripts.fetch_osm_rail --preset krl-bogor --input data/raw/krl_bogor_overpass.json

Online usage (downloads from Overpass, optionally saves the raw response):
    python -m scripts.fetch_osm_rail --preset mrt-ns --save-raw

Track stitching: every OSM `way` is broken into graph edges (nodes keyed by coordinate so shared
OSM nodes merge), way endpoints are bridged to any node within `--tolerance-m`, then a Dijkstra
shortest path is taken between each pair of consecutive stations. This ignores depot spurs,
sidings and wye branches, and survives shuffled/reversed way order and tiny mapping gaps.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from backend.geometry import Coord, haversine_m
from scripts.jabodetabek_catalog import (PRESETS, RailPreset, StationSpec, normalize_key,
                                         write_rail_outputs)
from scripts.validate_rail_tracks import format_report, validate_rail_dir

DEFAULT_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
FALLBACK_OVERPASS_URLS = (
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
STATION_RAILWAY_TAGS = {"station", "halt", "stop"}
STATION_PT_TAGS = {"station", "stop_position"}
GRID_DEG = 0.0005  # ~55 m buckets for gap bridging


def build_overpass_query(preset: RailPreset, timeout_s: int = 180) -> str:
    s, w, n, e = preset.bbox()
    bbox = f"({s:.5f},{w:.5f},{n:.5f},{e:.5f})"
    way_parts = "\n  ".join(f"{sel}{bbox};" for sel in preset.overpass_way_selectors)
    return (
        f"[out:json][timeout:{timeout_s}];\n"
        "(\n"
        f"  {way_parts}\n"
        f'  node["railway"~"^(station|halt|stop)$"]{bbox};\n'
        f'  node["public_transport"="station"]{bbox};\n'
        ");\n"
        "out body;\n>;\nout skel qt;\n"
    )


def fetch_overpass(query: str, url: str = DEFAULT_OVERPASS_URL, timeout_s: int = 240) -> dict[str, Any]:
    """Download JSON from Overpass with retry/mirror fallback on 429/5xx (never used in tests)."""
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    urls = [url, *(u for u in FALLBACK_OVERPASS_URLS if u != url)]
    last_exc: Exception | None = None
    for idx, target_url in enumerate(urls):
        for attempt in range(2):
            req = urllib.request.Request(target_url, data=data, headers={"User-Agent": "JDTrack-OSM-Rail/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - explicit Overpass URL
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code in (429, 502, 503, 504):
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise
            except Exception as exc:
                last_exc = exc
                time.sleep(1.5)
        if idx < len(urls) - 1:
            print(f"Mirror {target_url} failed ({last_exc}); trying next Overpass endpoint...")
    assert last_exc is not None
    raise last_exc


@dataclass(frozen=True)
class OsmStation:
    name: str
    lon: float
    lat: float


def parse_overpass(
    payload: dict[str, Any], allowed_railway: Sequence[str] | None = None
) -> tuple[list[list[Coord]], list[OsmStation]]:
    """Extract railway way polylines and named station nodes from an Overpass JSON response."""
    elements = payload.get("elements") or []
    node_coords: dict[int, Coord] = {}
    node_tags: dict[int, dict[str, str]] = {}
    for el in elements:
        if el.get("type") == "node" and "lon" in el and "lat" in el:
            node_coords[el["id"]] = (float(el["lon"]), float(el["lat"]))
            if el.get("tags"):
                node_tags[el["id"]] = el["tags"]

    allowed = set(allowed_railway) if allowed_railway else None
    ways: list[list[Coord]] = []
    for el in elements:
        if el.get("type") != "way":
            continue
        tags = el.get("tags") or {}
        railway = tags.get("railway")
        if not railway or (allowed is not None and railway not in allowed):
            continue
        if el.get("geometry"):
            coords = [(float(p["lon"]), float(p["lat"])) for p in el["geometry"]]
        else:
            coords = [node_coords[nid] for nid in el.get("nodes", []) if nid in node_coords]
        if len(coords) >= 2:
            ways.append(coords)

    stations: list[OsmStation] = []
    for nid, tags in node_tags.items():
        name = tags.get("name") or tags.get("name:id")
        if not name:
            continue
        if tags.get("railway") in STATION_RAILWAY_TAGS or tags.get("public_transport") in STATION_PT_TAGS:
            lon, lat = node_coords[nid]
            stations.append(OsmStation(name, lon, lat))
    return ways, stations


class RailGraph:
    """Undirected weighted graph of rail nodes keyed by rounded coordinates."""

    def __init__(self, ways: Sequence[Sequence[Coord]], tolerance_m: float = 25.0):
        self.coords: list[Coord] = []
        self._index: dict[tuple[float, float], int] = {}
        self.adj: dict[int, dict[int, float]] = defaultdict(dict)
        endpoints: set[int] = set()
        for way in ways:
            ids = [self._node(c) for c in way]
            for a, b in zip(ids, ids[1:]):
                if a != b:
                    self._edge(a, b)
            endpoints.add(ids[0])
            endpoints.add(ids[-1])
        self._bridge_gaps(endpoints, tolerance_m)

    def _node(self, c: Coord) -> int:
        key = (round(c[0], 7), round(c[1], 7))
        nid = self._index.get(key)
        if nid is None:
            nid = len(self.coords)
            self._index[key] = nid
            self.coords.append((float(c[0]), float(c[1])))
        return nid

    def _edge(self, a: int, b: int, weight: float | None = None) -> None:
        w = haversine_m(self.coords[a], self.coords[b]) if weight is None else weight
        if b not in self.adj[a] or w < self.adj[a][b]:
            self.adj[a][b] = w
            self.adj[b][a] = w

    def _bridge_gaps(self, endpoints: set[int], tolerance_m: float) -> None:
        if tolerance_m <= 0:
            return
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for nid, (lon, lat) in enumerate(self.coords):
            grid[(math.floor(lon / GRID_DEG), math.floor(lat / GRID_DEG))].append(nid)
        for e in endpoints:
            lon, lat = self.coords[e]
            gx, gy = math.floor(lon / GRID_DEG), math.floor(lat / GRID_DEG)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for other in grid.get((gx + dx, gy + dy), ()):
                        if other == e or other in self.adj[e]:
                            continue
                        d = haversine_m(self.coords[e], self.coords[other])
                        if d <= tolerance_m:
                            self._edge(e, other, d)

    def nearest_node(self, lon: float, lat: float) -> tuple[int, float]:
        best, best_d = -1, math.inf
        for nid, c in enumerate(self.coords):
            if nid not in self.adj:
                continue
            d = haversine_m((lon, lat), c)
            if d < best_d:
                best, best_d = nid, d
        if best < 0:
            raise ValueError("Rail graph is empty")
        return best, best_d

    def shortest_path(self, src: int, dst: int) -> list[int]:
        if src == dst:
            return [src]
        dist = {src: 0.0}
        prev: dict[int, int] = {}
        heap = [(0.0, src)]
        while heap:
            d, u = heapq.heappop(heap)
            if u == dst:
                break
            if d > dist.get(u, math.inf):
                continue
            for v, w in self.adj[u].items():
                nd = d + w
                if nd < dist.get(v, math.inf):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(heap, (nd, v))
        if dst not in dist:
            raise ValueError(
                f"No rail path between {self.coords[src]} and {self.coords[dst]} "
                "(disconnected tracks? try a larger --tolerance-m)"
            )
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        return path[::-1]


def match_stations(
    specs: Sequence[StationSpec], osm_stations: Sequence[OsmStation], max_match_m: float = 2500.0
) -> list[tuple[StationSpec, float, float, str]]:
    """Match preset stations to OSM station nodes (exact key first, then containment, nearest)."""
    normalized = [(normalize_key(s.name), s) for s in osm_stations]
    matched: list[tuple[StationSpec, float, float, str]] = []
    for spec in specs:
        keys = set(spec.osm_keys) | spec.keys()
        exact = [s for n, s in normalized if n in keys]
        contains = [s for n, s in normalized if any(k and len(k) >= 4 and k in n for k in spec.osm_keys)]
        chosen: OsmStation | None = None
        for pool in (exact, contains):
            near = [(haversine_m((spec.lon, spec.lat), (s.lon, s.lat)), s) for s in pool]
            near = [x for x in near if x[0] <= max_match_m]
            if near:
                chosen = min(near, key=lambda x: x[0])[1]
                break
        if chosen is not None:
            matched.append((spec, chosen.lon, chosen.lat, "osm"))
        else:
            matched.append((spec, spec.lon, spec.lat, "catalog"))
    return matched


@dataclass
class StitchResult:
    coords: list[Coord]
    station_points: list[tuple[StationSpec, float, float]]
    station_sources: list[str]
    length_m: float


def stitch_from_payload(
    payload: dict[str, Any],
    stations: Sequence[StationSpec],
    *,
    allowed_railway: Sequence[str] | None = None,
    tolerance_m: float = 25.0,
    max_snap_m: float = 400.0,
) -> StitchResult:
    """Stitch a continuous track from the first to the last station via consecutive shortest paths."""
    if len(stations) < 2:
        raise ValueError("Need at least 2 stations to stitch a track")
    ways, osm_stations = parse_overpass(payload, allowed_railway)
    if not ways:
        raise ValueError("Overpass payload contains no matching railway ways")
    graph = RailGraph(ways, tolerance_m=tolerance_m)
    matched = match_stations(stations, osm_stations)

    snapped: list[int] = []
    for spec, lon, lat, _src in matched:
        nid, d = graph.nearest_node(lon, lat)
        if d > max_snap_m:
            raise ValueError(f"Station {spec.name} is {d:.0f} m from any track (max {max_snap_m:.0f} m)")
        snapped.append(nid)

    path = [snapped[0]]
    station_idx = [0]
    for a, b in zip(snapped, snapped[1:]):
        seg = graph.shortest_path(a, b)
        path.extend(seg[1:])
        station_idx.append(len(path) - 1)

    coords = [graph.coords[i] for i in path]
    length = sum(haversine_m(a, b) for a, b in zip(coords, coords[1:]))
    if length <= 0:
        raise ValueError("Stitched track has zero length")
    points = [(spec, *coords[idx]) for (spec, *_rest), idx in zip(matched, station_idx)]
    return StitchResult(
        coords=coords,
        station_points=[(p[0], p[1], p[2]) for p in points],
        station_sources=[m[3] for m in matched],
        length_m=length,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch & stitch OSM rail track for a JDTrack preset.")
    parser.add_argument("--preset", choices=sorted(PRESETS), required=True)
    parser.add_argument("--input", type=Path, help="Local Overpass JSON (offline mode)")
    parser.add_argument("--output-dir", type=Path, help="Default: data/real/<preset>")
    parser.add_argument("--parallel-offset-m", type=float, default=4.5,
                        help="Total separation between directions (0 if OSM already double-track)")
    parser.add_argument("--tolerance-m", type=float, default=25.0)
    parser.add_argument("--max-snap-m", type=float, default=400.0)
    parser.add_argument("--overpass-url", default=DEFAULT_OVERPASS_URL)
    parser.add_argument("--save-raw", action="store_true", help="Save downloaded Overpass JSON")
    parser.add_argument("--print-query", action="store_true")
    parser.add_argument("--no-validate", action="store_true", help="Skip automatic geometry validation")
    args = parser.parse_args()

    preset = PRESETS[args.preset]
    out_dir = args.output_dir or Path("data/real") / preset.preset
    query = build_overpass_query(preset)
    if args.print_query:
        print(query)
        return

    if args.input:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        print(f"Downloading {preset.preset} from {args.overpass_url} ...")
        payload = fetch_overpass(query, args.overpass_url)
        if args.save_raw:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "raw_overpass.json").write_text(json.dumps(payload), encoding="utf-8")

    result = stitch_from_payload(
        payload,
        preset.stations,
        allowed_railway=preset.allowed_railway,
        tolerance_m=args.tolerance_m,
        max_snap_m=args.max_snap_m,
    )
    write_rail_outputs(preset, result.coords, result.station_points, out_dir,
                       parallel_offset_m=args.parallel_offset_m, source="osm")
    fallback = [s.name for (s, *_), src in zip(result.station_points, result.station_sources) if src != "osm"]
    print(f"Stitched {preset.preset}: {len(result.coords)} vertices, {result.length_m / 1000:.2f} km -> {out_dir}")
    if fallback:
        print(f"Warning: stations matched via catalog coordinates (not OSM): {', '.join(fallback)}")
    if not args.no_validate:
        report = validate_rail_dir(out_dir)
        print(format_report(report))
        if not report.ok:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
