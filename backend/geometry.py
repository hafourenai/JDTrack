"""Small, dependency free geometry helpers. Coordinates are (longitude, latitude)."""
from bisect import bisect_right
from math import atan2, cos, degrees, pi, radians, sin, sqrt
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


def project_point_with_offset(
    coords: Sequence[Coord], cum: Sequence[float], point: Coord
) -> tuple[float, float, float, float]:
    """Project point onto polyline, returning (dist_along_m, offset_m, snapped_lon, snapped_lat)."""
    scale = cos(radians(point[1]))
    best_sq = float("inf")
    best_dist = 0.0
    best_lon, best_lat = coords[0]
    for i, (a, b) in enumerate(zip(coords, coords[1:])):
        ax, ay = (a[0] - point[0]) * scale, a[1] - point[1]
        dx, dy = (b[0] - a[0]) * scale, b[1] - a[1]
        denom = dx * dx + dy * dy
        t = max(0.0, min(1.0, -(ax * dx + ay * dy) / denom)) if denom else 0.0
        sq = (ax + t * dx) ** 2 + (ay + t * dy) ** 2
        if sq < best_sq:
            best_sq = sq
            best_dist = cum[i] + t * (cum[i + 1] - cum[i])
            best_lon = a[0] + t * (b[0] - a[0])
            best_lat = a[1] + t * (b[1] - a[1])
    offset_m = haversine_m(point, (best_lon, best_lat))
    return best_dist, offset_m, best_lon, best_lat


def project_distance_m(coords: Sequence[Coord], cum: Sequence[float], point: Coord) -> float:
    """Project onto segments in a local plane; suitable for city scale patterns."""
    return project_point_with_offset(coords, cum, point)[0]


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


def offset_polyline_m(coords: Sequence[Coord], offset_m: float) -> list[Coord]:
    """Offset a (lon, lat) polyline laterally by offset_m metres (+ = left of travel)."""
    if len(coords) < 2 or offset_m == 0.0:
        return list(coords)

    m_per_deg_lat = (pi / 180.0) * EARTH_M
    seg_normals: list[tuple[float, float]] = []
    for a, b in zip(coords, coords[1:]):
        mid_lat = 0.5 * (a[1] + b[1])
        m_per_deg_lon = m_per_deg_lat * max(0.01, cos(radians(mid_lat)))
        dx = (b[0] - a[0]) * m_per_deg_lon
        dy = (b[1] - a[1]) * m_per_deg_lat
        length = sqrt(dx * dx + dy * dy)
        if length == 0.0:
            seg_normals.append((0.0, 0.0))
        else:
            # Left-hand perpendicular unit vector (-ty, tx)
            seg_normals.append((-dy / length, dx / length))

    result: list[Coord] = []
    max_miter = 1.5 * abs(offset_m)
    for i, (lon, lat) in enumerate(coords):
        if i == 0:
            nx, ny = seg_normals[0]
            shift_x, shift_y = nx * offset_m, ny * offset_m
        elif i == len(coords) - 1:
            nx, ny = seg_normals[-1]
            shift_x, shift_y = nx * offset_m, ny * offset_m
        else:
            n1x, n1y = seg_normals[i - 1]
            n2x, n2y = seg_normals[i]
            bx, by = n1x + n2x, n1y + n2y
            blen = sqrt(bx * bx + by * by)
            if blen < 1e-6:
                shift_x, shift_y = n2x * offset_m, n2y * offset_m
            else:
                ux, uy = bx / blen, by / blen
                denom = max(0.5, ux * n2x + uy * n2y)
                dist = max(-max_miter, min(max_miter, offset_m / denom))
                shift_x, shift_y = ux * dist, uy * dist

        m_per_deg_lon = m_per_deg_lat * max(0.01, cos(radians(lat)))
        result.append((lon + shift_x / m_per_deg_lon, lat + shift_y / m_per_deg_lat))
    return result


def _rdp_open_m(points: Sequence[Coord], tolerance_m: float) -> list[Coord]:
    """Iterative Ramer-Douglas-Peucker simplification in local equirectangular metres."""
    n = len(points)
    if n <= 2:
        return list(points)

    mid_lat = sum(p[1] for p in points) / n
    m_per_deg_lat = (pi / 180.0) * EARTH_M
    m_per_deg_lon = m_per_deg_lat * max(0.01, cos(radians(mid_lat)))
    xy = [(p[0] * m_per_deg_lon, p[1] * m_per_deg_lat) for p in points]

    keep = [False] * n
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, n - 1)]
    tol_sq = tolerance_m * tolerance_m

    while stack:
        lo, hi = stack.pop()
        if hi <= lo + 1:
            continue
        ax, ay = xy[lo]
        bx, by = xy[hi]
        dx, dy = bx - ax, by - ay
        seg_len_sq = dx * dx + dy * dy
        max_dist_sq = -1.0
        split_idx = -1
        for i in range(lo + 1, hi):
            px, py = xy[i]
            if seg_len_sq == 0.0:
                dist_sq = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
                qx, qy = ax + t * dx, ay + t * dy
                dist_sq = (px - qx) ** 2 + (py - qy) ** 2
            if dist_sq > max_dist_sq:
                max_dist_sq = dist_sq
                split_idx = i
        if max_dist_sq > tol_sq and split_idx != -1:
            keep[split_idx] = True
            stack.append((lo, split_idx))
            stack.append((split_idx, hi))

    return [points[i] for i in range(n) if keep[i]]


def simplify_polyline_m(coords: Sequence[Coord], tolerance_m: float = 3.5) -> list[Coord]:
    """Simplify a (lon, lat) polyline in metres while preserving endpoints and closed loops."""
    if not coords:
        return []
    deduped: list[Coord] = [coords[0]]
    for pt in coords[1:]:
        if pt != deduped[-1]:
            deduped.append(pt)
    if len(deduped) <= 2 or tolerance_m <= 0:
        return deduped
    # Split closed loops at midpoint so RDP cannot collapse the loop into two identical endpoints.
    if deduped[0] == deduped[-1]:
        mid = len(deduped) // 2
        left = _rdp_open_m(deduped[: mid + 1], tolerance_m)
        right = _rdp_open_m(deduped[mid:], tolerance_m)
        return left[:-1] + right
    return _rdp_open_m(deduped, tolerance_m)


def _merge_candidates(cands: list[tuple[float, float]], merge_dist_m: float = 35.0) -> list[tuple[float, float]]:
    """Sort candidates by distance along pattern and merge nearby ones keeping smaller offset."""
    if not cands:
        return []
    ordered = sorted(cands, key=lambda c: c[0])
    merged: list[tuple[float, float]] = [ordered[0]]
    for dist_m, off_m in ordered[1:]:
        prev_dist, prev_off = merged[-1]
        if dist_m - prev_dist <= merge_dist_m:
            if off_m < prev_off:
                merged[-1] = (dist_m, off_m)
        else:
            merged.append((dist_m, off_m))
    return merged


def locate_stops_along_pattern(
    coords: Sequence[Coord], cum: Sequence[float], points: Sequence[Coord]
) -> list[float]:
    """Project an ordered stop list onto a pattern monotonically using dynamic programming.

    Handles divided boulevards, U-turns, and terminal loops where independent nearest-point
    projection snaps later stops onto earlier return-leg segments.
    """
    n_stops = len(points)
    if n_stops == 0:
        return []
    total_len = cum[-1]
    n_segs = len(coords) - 1
    if n_segs <= 0 or total_len <= 0:
        return [0.0] * n_stops

    all_cands: list[list[tuple[float, float]]] = []
    for k, pt in enumerate(points):
        scale = cos(radians(pt[1]))
        seg_hits: list[tuple[float, float]] = []
        best_dist = 0.0
        best_off = float("inf")
        for i in range(n_segs):
            a, b = coords[i], coords[i + 1]
            ax, ay = (a[0] - pt[0]) * scale, a[1] - pt[1]
            dx, dy = (b[0] - a[0]) * scale, b[1] - a[1]
            denom = dx * dx + dy * dy
            t = max(0.0, min(1.0, -(ax * dx + ay * dy) / denom)) if denom else 0.0
            d_along = cum[i] + t * (cum[i + 1] - cum[i])
            snapped = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            off_m = haversine_m(pt, snapped)
            seg_hits.append((d_along, off_m))
            if off_m < best_off:
                best_off = off_m
                best_dist = d_along

        raw_cands: list[tuple[float, float]] = [(best_dist, best_off)]
        for i, (d_along, off_m) in enumerate(seg_hits):
            if off_m > 300.0:
                continue
            prev_off = seg_hits[i - 1][1] if i > 0 else float("inf")
            next_off = seg_hits[i + 1][1] if i < n_segs - 1 else float("inf")
            if off_m <= prev_off and off_m <= next_off:
                raw_cands.append((d_along, off_m))

        if k == 0:
            d0 = haversine_m(pt, coords[0])
            if d0 <= 300.0:
                raw_cands.append((0.0, d0))
        if k == n_stops - 1:
            d_end = haversine_m(pt, coords[-1])
            if d_end <= 300.0:
                raw_cands.append((total_len, d_end))

        merged = _merge_candidates(raw_cands, merge_dist_m=35.0)
        if len(merged) > 10:
            top = sorted(merged, key=lambda c: c[1])[:8]
            keep_set = set(top)
            keep_set.add(merged[0])
            keep_set.add(merged[-1])
            merged = sorted(keep_set, key=lambda c: c[0])
        all_cands.append(merged)

    # DP over stop index k -> candidate index j
    dp_cost: list[list[float]] = []
    dp_prev: list[list[int]] = []

    first_costs = [
        off + 0.002 * d + (0.002 * (total_len - d) if n_stops == 1 else 0.0)
        for d, off in all_cands[0]
    ]
    dp_cost.append(first_costs)
    dp_prev.append([-1] * len(all_cands[0]))

    for k in range(1, n_stops):
        prev_cands = all_cands[k - 1]
        prev_costs = dp_cost[-1]
        cur_cands = all_cands[k]
        cur_costs: list[float] = []
        cur_prev: list[int] = []
        end_bias = 0.002 if k == n_stops - 1 else 0.0
        for d_cur, off_cur in cur_cands:
            node_cost = off_cur + end_bias * (total_len - d_cur)
            best_total = float("inf")
            best_j = 0
            for j, (d_prev, _) in enumerate(prev_cands):
                if d_cur >= d_prev:
                    penalty = 0.0
                elif d_prev - 25.0 <= d_cur:
                    penalty = 0.5 * (d_prev - d_cur)
                else:
                    penalty = 1000.0 + 2.0 * (d_prev - d_cur)
                cand_total = prev_costs[j] + penalty + node_cost
                if cand_total < best_total:
                    best_total = cand_total
                    best_j = j
            cur_costs.append(best_total)
            cur_prev.append(best_j)
        dp_cost.append(cur_costs)
        dp_prev.append(cur_prev)

    # Backtrack optimal assignment
    idx = min(range(len(dp_cost[-1])), key=lambda j: dp_cost[-1][j])
    chosen: list[float] = [0.0] * n_stops
    for k in range(n_stops - 1, -1, -1):
        chosen[k] = all_cands[k][idx][0]
        idx = dp_prev[k][idx]

    # Guarantee strict monotonicity within [0, total_len]
    res: list[float] = [max(0.0, min(total_len, chosen[0]))]
    for k in range(1, n_stops):
        res.append(max(res[-1], min(total_len, chosen[k])))
    return res
