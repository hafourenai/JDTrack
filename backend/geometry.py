"""Small, dependency free geometry helpers. Coordinates are (longitude, latitude)."""
from bisect import bisect_right
from math import atan2, cos, degrees, radians, sin, sqrt
from typing import Sequence

Coord = tuple[float, float]
EARTH_M = 6_371_008.8


def haversine_m(a: Coord, b: Coord) -> float:
    lat1, lat2 = radians(a[1]), radians(b[1])
    dlat, dlon = lat2 - lat1, radians(b[0] - a[0])
    h = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return 2 * EARTH_M * atan2(sqrt(min(1, h)), sqrt(max(0, 1 - h)))


def build_cumulative_distances(coords: Sequence[Coord]) -> list[float]:
    if len(coords) < 2:
        raise ValueError("A pattern needs at least two coordinates")
    distances = [0.0]
    for a, b in zip(coords, coords[1:]):
        distances.append(distances[-1] + haversine_m(a, b))
    if distances[-1] == 0:
        raise ValueError("Pattern length must be positive")
    return distances


def bearing_deg(a: Coord, b: Coord) -> float:
    dlon = radians(b[0] - a[0])
    lat1, lat2 = radians(a[1]), radians(b[1])
    return degrees(atan2(sin(dlon) * cos(lat2),
                         cos(lat1) * sin(lat2) - sin(lat1) * cos(lat2) * cos(dlon))) % 360


def interpolate_on_pattern(coords: Sequence[Coord], cum: Sequence[float],
                           distance: float) -> tuple[float, float, float]:
    if len(coords) != len(cum) or len(coords) < 2 or cum[-1] <= 0:
        raise ValueError("Invalid pattern")
    d = max(0.0, min(distance, cum[-1]))
    i = min(len(coords) - 2, max(0, bisect_right(cum, d) - 1))
    while i > 0 and cum[i + 1] == cum[i]:
        i -= 1
    a, b = coords[i], coords[i + 1]
    span = cum[i + 1] - cum[i]
    f = (d - cum[i]) / span if span else 0.0
    return a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]), bearing_deg(a, b)


def project_distance_m(coords: Sequence[Coord], cum: Sequence[float], point: Coord) -> float:
    """Project onto segments in a local plane; suitable for city scale patterns."""
    scale = cos(radians(point[1]))
    best_sq, best_dist = float("inf"), 0.0
    for i, (a, b) in enumerate(zip(coords, coords[1:])):
        ax, ay = (a[0] - point[0]) * scale, a[1] - point[1]
        dx, dy = (b[0] - a[0]) * scale, b[1] - a[1]
        denom = dx * dx + dy * dy
        t = max(0.0, min(1.0, -(ax * dx + ay * dy) / denom)) if denom else 0.0
        sq = (ax + t * dx) ** 2 + (ay + t * dy) ** 2
        if sq < best_sq:
            best_sq, best_dist = sq, cum[i] + t * (cum[i + 1] - cum[i])
    return best_dist


def locate_stop(coords: Sequence[Coord], cum: Sequence[float], point: Coord,
                connection: object | None = None) -> float:
    """Use PostGIS fraction when supplied; otherwise use the offline projection."""
    if connection is None:
        return project_distance_m(coords, cum, point)
    wkt = "LINESTRING(" + ",".join(f"{x} {y}" for x, y in coords) + ")"
    with connection.cursor() as cur:  # type: ignore[attr-defined]
        cur.execute("SELECT ST_LineLocatePoint(ST_GeomFromText(%s,4326), "
                    "ST_SetSRID(ST_MakePoint(%s,%s),4326))", (wkt, *point))
        fraction = float(cur.fetchone()[0])
    return fraction * cum[-1]
