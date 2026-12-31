"""Build versioned snapshots from an enriched Jabodetabek seed or a local GTFS zip."""
from datetime import date as dt_date
import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import re
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from backend.schedule import route_metadata

from backend.geometry import (Coord, build_cumulative_distances, haversine_m,
                              interpolate_on_pattern, locate_stop,
                              locate_stops_along_pattern, offset_polyline_m,
                              project_distance_m, project_point_with_offset,
                              simplify_polyline_m)

Data = dict[str, Any]
PARALLEL_HALF_OFFSET_M = 2.5  # +2.5m left per direction -> ~5.0m track separation


def pattern(pid: str, rid: str, coords: list[Coord], stops: list[Data], direction: int = 0) -> Data:
    cum = build_cumulative_distances(coords)
    stop_dists = locate_stops_along_pattern(
        coords, cum, [(s["lon"], s["lat"]) for s in stops]
    )
    return {
        "pattern_id": pid,
        "route_id": rid,
        "direction_id": direction,
        "coords": [[round(lon, 6), round(lat, 6)] for lon, lat in coords],
        "cum_dist_m": cum,
        "total_length_m": cum[-1],
        "stops": [
            {
                "stop_seq": i,
                "stop_id": s["stop_id"],
                "stop_dist_m": round(stop_dists[i], 2),
                "dwell_sec": s["default_dwell_s"],
            }
            for i, s in enumerate(stops)
        ],
    }


def map_corridors(p: Data, corridors: list[Data]) -> list[Data]:
    """Map corridors overlapping a pattern by endpoints or ~150m sampled proximity."""
    coords = [(c[0], c[1]) for c in p["coords"]]
    cum = p["cum_dist_m"]
    result = []
    for c in corridors:
        c_coords = c["coords"]
        a, b = c_coords[0], c_coords[-1]
        pa = project_distance_m(coords, cum, a)
        pb = project_distance_m(coords, cum, b)
        start, end = sorted((pa, pb))
        x, y, _ = interpolate_on_pattern(coords, cum, pa)
        u, v, _ = interpolate_on_pattern(coords, cum, pb)
        if end - start > 1 and max(haversine_m(a, (x, y)), haversine_m(b, (u, v))) < 500:
            result.append(
                {
                    "pattern_id": p["pattern_id"],
                    "start_dist_m": start,
                    "end_dist_m": end,
                    "corridor_id": c["corridor_id"],
                }
            )
            continue

        # Partial overlap fallback: sample corridor polyline every ~150m.
        matched: list[float] = []
        for s_a, s_b in zip(c_coords, c_coords[1:]):
            seg_len = haversine_m(s_a, s_b)
            steps = max(1, int(seg_len // 150) + 1)
            for idx in range(steps + 1):
                frac = idx / steps
                sample = (s_a[0] + frac * (s_b[0] - s_a[0]), s_a[1] + frac * (s_b[1] - s_a[1]))
                dist_m, offset_m, _, _ = project_point_with_offset(coords, cum, sample)
                if offset_m <= 250.0:
                    matched.append(dist_m)
        if len(matched) >= 2:
            m_start, m_end = min(matched), max(matched)
            if m_end - m_start > 20.0:
                result.append(
                    {
                        "pattern_id": p["pattern_id"],
                        "start_dist_m": m_start,
                        "end_dist_m": m_end,
                        "corridor_id": c["corridor_id"],
                    }
                )
    return result


def _build_bidirectional_route(
    *,
    route_id: str,
    operator_code: str,
    short_name: str,
    long_name: str,
    mode_category: str,
    traffic_weight: float,
    color_hex: str,
    stations: list[tuple[str, float, float]],
    waypoints: list[Coord],
    dwell_sec: int,
    duration_sec: int,
    car_count: int,
    car_length_m: float,
    headway_fn,
    dir0_headsign: str,
    dir1_headsign: str,
    dir0_label_fn,
    dir1_label_fn,
    dir1_phase_offset_sec: int = 0,
    parallel_half_offset_m: float = PARALLEL_HALF_OFFSET_M,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    route = dict(
        route_id=route_id,
        operator_code=operator_code,
        short_name=short_name,
        long_name=long_name,
        mode_category=mode_category,
        traffic_weight=traffic_weight,
        color_hex=color_hex,
    )
    fwd_stops: list[dict[str, Any]] = []
    for i, (name, lon, lat) in enumerate(stations):
        fwd_stops.append(
            dict(stop_id=f"{route_id}:s{i}", name=name, lon=lon, lat=lat, default_dwell_s=dwell_sec)
        )

    rev_stops = list(reversed(fwd_stops))
    fwd_coords = offset_polyline_m(waypoints, parallel_half_offset_m)
    rev_coords = offset_polyline_m(list(reversed(waypoints)), parallel_half_offset_m)

    p0 = pattern(f"{route_id}:p0", route_id, fwd_coords, fwd_stops, direction=0)
    p1 = pattern(f"{route_id}:p1", route_id, rev_coords, rev_stops, direction=1)

    trips: list[dict[str, Any]] = []
    stop_times: list[dict[str, Any]] = []

    def schedule_direction(pat: Data, headsign: str, label_fn, phase_offset: int) -> None:
        total_dwell = dwell_sec * max(0, len(pat["stops"]) - 2)
        run_sec = max(60, duration_sec - total_dwell)
        start = 5 * 3600 + phase_offset
        idx = 0
        while start < 23 * 3600:
            tid = f"{pat['pattern_id']}:{start}"
            train_no = label_fn(idx, start)
            trips.append(
                dict(
                    trip_id=tid,
                    route_id=route_id,
                    pattern_id=pat["pattern_id"],
                    service_mask=127,
                    start_sec=start,
                    end_sec=start + duration_sec,
                    train_number=train_no,
                    headsign=headsign,
                    car_count=car_count,
                    car_length_m=car_length_m,
                )
            )
            cum_dwell = 0
            last_idx = len(pat["stops"]) - 1
            for s in pat["stops"]:
                seq = s["stop_seq"]
                arr = start + round(run_sec * s["stop_dist_m"] / pat["total_length_m"]) + cum_dwell
                d = dwell_sec if 0 < seq < last_idx else 0
                dep = arr + d
                cum_dwell += d
                stop_times.append(
                    dict(trip_id=tid, stop_seq=seq, arrival_sec=arr, departure_sec=dep)
                )
            step = headway_fn(start)
            start += step
            idx += 1

    schedule_direction(p0, dir0_headsign, dir0_label_fn, 0)
    schedule_direction(p1, dir1_headsign, dir1_label_fn, dir1_phase_offset_sec)
    return route, fwd_stops, [p0, p1], trips, stop_times


def seed_jabodetabek() -> Data:
    # Illustrative geometry and schedules centered on Central Jakarta – Depok corridors.
    routes: list[Data] = []
    stops: list[Data] = []
    patterns: list[Data] = []
    trips: list[Data] = []
    stop_times: list[Data] = []

    def add_route_bundle(bundle):
        r, ss, ps, ts, sts = bundle
        routes.append(r)
        stops.extend(ss)
        patterns.extend(ps)
        trips.extend(ts)
        stop_times.extend(sts)

    # 1. KRL Lin Bogor (Bogor – Depok – Manggarai – Gondangdia – Juanda – Jakarta Kota)
    # Direction 0: Bogor -> Jakarta Kota (even KA numbers, includes KA 1192 near 07:00 Depok)
    # Direction 1: Jakarta Kota -> Bogor (odd KA numbers, includes KA 1507)
    krl_stations = [
        ("Bogor", 106.7906, -6.5946),
        ("Depok", 106.8172, -6.4049),
        ("Depok Baru", 106.8217, -6.3911),
        ("Pondok Cina", 106.8322, -6.3690),
        ("Universitas Indonesia", 106.8318, -6.3606),
        ("Manggarai", 106.8502, -6.2099),
        ("Cikini", 106.8413, -6.1984),
        ("Gondangdia", 106.8326, -6.1860),
        ("Juanda", 106.8305, -6.1667),
        ("Jakarta Kota", 106.8146, -6.1376),
    ]
    krl_waypoints: list[Coord] = [
        (106.7906, -6.5946),  # Bogor
        (106.7995, -6.5350),  # Cilebut
        (106.7945, -6.4930),  # Bojong Gede
        (106.8035, -6.4495),  # Citayam
        (106.8172, -6.4049),  # Depok
        (106.8217, -6.3911),  # Depok Baru
        (106.8322, -6.3690),  # Pondok Cina
        (106.8318, -6.3606),  # UI
        (106.8350, -6.3305),  # Lenteng Agung
        (106.8422, -6.3045),  # Tanjung Barat
        (106.8452, -6.2842),  # Pasar Minggu
        (106.8482, -6.2582),  # Kalibata / Duren Kalibata
        (106.8565, -6.2385),  # Cawang / Tebet curve
        (106.8502, -6.2099),  # Manggarai
        (106.8413, -6.1984),  # Cikini
        (106.8326, -6.1860),  # Gondangdia
        (106.8308, -6.1755),  # Gambir elevated
        (106.8305, -6.1667),  # Juanda
        (106.8278, -6.1565),  # Sawah Besar
        (106.8266, -6.1489),  # Mangga Besar
        (106.8146, -6.1376),  # Jakarta Kota
    ]
    add_route_bundle(
        _build_bidirectional_route(
            route_id="KRL_BGR",
            operator_code="KCI",
            short_name="B",
            long_name="Lin Bogor (Bogor – Jakarta Kota)",
            mode_category="rail",
            traffic_weight=0.0,
            color_hex="#DC2626",
            stations=krl_stations,
            waypoints=krl_waypoints,
            dwell_sec=25,
            duration_sec=4500,  # 75 min end-to-end (~3 min Depok -> Depok Baru)
            car_count=8,
            car_length_m=20.0,
            headway_fn=lambda s: 600,  # every 10 min (whole minutes)
            dir0_headsign="Jakarta Kota",
            dir1_headsign="Bogor",
            dir0_label_fn=lambda idx, s: str(1174 + idx * 2),  # idx=9 (06:30) => KA 1192
            dir1_label_fn=lambda idx, s: str(1489 + idx * 2),  # idx=9 (06:35) => KA 1507
            dir1_phase_offset_sec=300,  # stagger 5 min for realistic crossings
        )
    )

    # 2. MRT Jakarta (Lebak Bulus – Bundaran HI, 2 directions, 6-car trains)
    mrt_stations = [
        ("Lebak Bulus", 106.7749, -6.2894),
        ("Fatmawati", 106.7926, -6.2925),
        ("Blok M", 106.7981, -6.2444),
        ("Senayan", 106.8024, -6.2266),
        ("Istora", 106.8086, -6.2223),
        ("Bendungan Hilir", 106.8179, -6.2150),
        ("Dukuh Atas", 106.8228, -6.2008),
        ("Bundaran HI", 106.8230, -6.1931),
    ]
    mrt_waypoints: list[Coord] = [
        (106.7749, -6.2894),
        (106.7926, -6.2925),
        (106.7981, -6.2444),
        (106.8024, -6.2266),
        (106.8086, -6.2223),
        (106.8179, -6.2150),
        (106.8228, -6.2008),
        (106.8230, -6.1931),
    ]
    add_route_bundle(
        _build_bidirectional_route(
            route_id="MRT_NS",
            operator_code="MRT",
            short_name="M",
            long_name="MRT Lebak Bulus – Bundaran HI",
            mode_category="rail",
            traffic_weight=0.0,
            color_hex="#2563EB",
            stations=mrt_stations,
            waypoints=mrt_waypoints,
            dwell_sec=20,
            duration_sec=1740,  # 29 min
            car_count=6,
            car_length_m=20.0,
            headway_fn=lambda s: 360 if 6 * 3600 <= s < 21 * 3600 else 600,
            dir0_headsign="Bundaran HI",
            dir1_headsign="Lebak Bulus",
            dir0_label_fn=lambda idx, s: f"MRT-{((idx * 2) % 40) + 2:02d}",
            dir1_label_fn=lambda idx, s: f"MRT-{((idx * 2) % 40) + 1:02d}",
            dir1_phase_offset_sec=180,  # staggered so trains cross near Dukuh Atas / Bundaran HI
        )
    )

    # 3. Bus TransJakarta & Feeder routes (clean dots, car_count=1)
    bus_defs = [
        dict(
            route_id="TJ_1",
            operator_code="TJ",
            short_name="1",
            long_name="Blok M – Kota",
            mode_category="brt",
            traffic_weight=0.4,
            color_hex="#0EA5E9",
            stations=[
                ("Blok M", 106.7987, -6.2435),
                ("Bundaran Senayan", 106.8022, -6.2275),
                ("Bendungan Hilir", 106.8171, -6.2155),
                ("Tosari", 106.8229, -6.1972),
                ("Bundaran HI", 106.8230, -6.1930),
                ("Sarinah", 106.8233, -6.1872),
                ("Monas", 106.8231, -6.1753),
                ("Harmoni", 106.8195, -6.1636),
                ("Kota", 106.8142, -6.1372),
            ],
            duration_sec=2700,
            headway_sec=360,
            dir0_headsign="Kota",
            dir1_headsign="Blok M",
        ),
        dict(
            route_id="TJ_2",
            operator_code="TJ",
            short_name="2",
            long_name="Pulo Gadung – Monas",
            mode_category="brt",
            traffic_weight=0.45,
            color_hex="#8B5CF6",
            stations=[
                ("Pulo Gadung", 106.9065, -6.1835),
                ("Cempaka Putih", 106.8685, -6.1755),
                ("Senen", 106.8425, -6.1774),
                ("Kwitang", 106.8350, -6.1815),
                ("Gambir", 106.8312, -6.1782),
                ("Kebon Sirih", 106.8235, -6.1832),
                ("Monas", 106.8228, -6.1752),
            ],
            duration_sec=2400,
            headway_sec=480,
            dir0_headsign="Monas",
            dir1_headsign="Pulo Gadung",
        ),
        dict(
            route_id="TJ_4C",
            operator_code="TJ",
            short_name="4C",
            long_name="Bundaran Senayan – TU Gas",
            mode_category="brt",
            traffic_weight=0.55,
            color_hex="#F97316",
            stations=[
                ("Bundaran Senayan", 106.8024, -6.2271),
                ("Dukuh Atas", 106.8222, -6.2028),
                ("Imam Bonjol", 106.8286, -6.1986),
                ("Menteng", 106.8376, -6.1968),
                ("Diponegoro", 106.8482, -6.1995),
                ("Pramuka", 106.8675, -6.1920),
                ("TU Gas", 106.8980, -6.1932),
            ],
            duration_sec=2520,
            headway_sec=480,
            dir0_headsign="TU Gas",
            dir1_headsign="Bundaran Senayan",
        ),
        dict(
            route_id="TJ_5M",
            operator_code="TJ",
            short_name="5M",
            long_name="Kampung Melayu – Tanah Abang",
            mode_category="mixed",
            traffic_weight=0.8,
            color_hex="#EC4899",
            stations=[
                ("Kampung Melayu", 106.8647, -6.2252),
                ("Matraman", 106.8558, -6.2030),
                ("Cikini", 106.8406, -6.1965),
                ("Gondangdia", 106.8330, -6.1862),
                ("Kebon Sirih", 106.8235, -6.1835),
                ("Tanah Abang", 106.8112, -6.1852),
            ],
            duration_sec=2100,
            headway_sec=480,
            dir0_headsign="Tanah Abang",
            dir1_headsign="Kampung Melayu",
        ),
        dict(
            route_id="FD_D11",
            operator_code="DP",
            short_name="D11",
            long_name="Terminal Depok – UI Margonda",
            mode_category="mixed",
            traffic_weight=0.9,
            color_hex="#16A34A",
            stations=[
                ("Terminal Depok", 106.8180, -6.4020),
                ("Margonda", 106.8290, -6.3770),
                ("Pondok Cina", 106.8310, -6.3700),
                ("UI Margonda", 106.8290, -6.3620),
            ],
            duration_sec=1500,
            headway_sec=360,
            dir0_headsign="UI Margonda",
            dir1_headsign="Terminal Depok",
        ),
    ]
    for bd in bus_defs:
        rid = bd["route_id"]
        h = bd["headway_sec"]
        add_route_bundle(
            _build_bidirectional_route(
                route_id=rid,
                operator_code=bd["operator_code"],
                short_name=bd["short_name"],
                long_name=bd["long_name"],
                mode_category=bd["mode_category"],
                traffic_weight=bd["traffic_weight"],
                color_hex=bd["color_hex"],
                stations=bd["stations"],
                waypoints=[(lon, lat) for _, lon, lat in bd["stations"]],
                dwell_sec=18,
                duration_sec=bd["duration_sec"],
                car_count=1,
                car_length_m=12.0,
                headway_fn=lambda s, step=h: step,
                dir0_headsign=bd["dir0_headsign"],
                dir1_headsign=bd["dir1_headsign"],
                dir0_label_fn=lambda idx, s, sn=bd["short_name"]: f"{sn}-{idx + 1:02d}",
                dir1_label_fn=lambda idx, s, sn=bd["short_name"]: f"{sn}-{idx + 51:02d}",
                dir1_phase_offset_sec=h // 2,
                parallel_half_offset_m=2.0,
            )
        )

    corridors = []
    for i, (name, a, b) in enumerate(
        [
            ("Sudirman – Thamrin", (106.8171, -6.2155), (106.8230, -6.1930)),
            ("Thamrin – Harmoni", (106.8230, -6.1930), (106.8195, -6.1636)),
            ("Kebon Sirih – Menteng", (106.8235, -6.1835), (106.8406, -6.1965)),
            ("Margonda Depok", (106.8180, -6.4020), (106.8290, -6.3770)),
            ("Pondok Cina – UI", (106.8310, -6.3700), (106.8290, -6.3620)),
        ]
    ):
        profile = [8.0 if 6 <= h < 10 or 16 <= h < 20 else 12.0 for h in range(24)]
        corridors.append(
            dict(
                corridor_id=f"C{i}",
                name=name,
                zone="Jabodetabek",
                coords=[a, b],
                freeflow_speed_mps=15.0,
                typical_speed_mps=profile,
            )
        )
    maps = [m for p in patterns for m in map_corridors(p, corridors)]
    return dict(
        routes=routes,
        stops=stops,
        patterns=patterns,
        trips=trips,
        stop_times=stop_times,
        corridors=corridors,
        corridor_map=maps,
    )


def _parse_gtfs_seconds(value: str) -> int:
    h, m, s = map(int, value.strip().split(":"))
    return h * 3600 + m * 60 + s


def _classify_gtfs_route(r: dict[str, str]) -> tuple[str, float, int, float]:
    """Return (mode_category, traffic_weight, car_count, car_length_m) from GTFS route."""
    rtype = (r.get("route_type") or "3").strip()
    if rtype in ("0", "1", "2"):
        return "rail", 0.0, 6, 20.0

    short = (r.get("route_short_name") or "").strip().upper()
    long = (r.get("route_long_name") or "").strip().lower()
    desc = (r.get("route_desc") or "").strip().lower()
    combined = f"{short.lower()} {long} {desc}"

    if "mikrotrans" in combined or "jaklingko" in combined or short.startswith("JAK"):
        return "mixed", 0.9, 1, 12.0
    if desc == "brt":
        return "brt", 0.4, 1, 12.0
    if any(
        k in combined
        for k in ("integrasi", "non-brt", "feeder", "royaltrans", "transjabodetabek", "rusun", "wisata")
    ):
        weight = 0.85 if ("feeder" in combined or "non-brt" in combined) else 0.8
        return "mixed", weight, 1, 12.0
    if rtype == "700" or "brt" in combined or "koridor" in combined or re.fullmatch(r"\d{1,2}[A-Z]?", short):
        return "brt", 0.4, 1, 12.0
    return "mixed", 0.9, 1, 12.0


def _gtfs_route_included(r: dict[str, str], tier: str) -> bool:
    """Filter GTFS routes by service tier (`brt`, `bus`, or `all`)."""
    if tier == "all":
        return True
    if tier == "brt":
        return _classify_gtfs_route(r)[0] == "brt"
    if tier == "bus":
        short_upper = (r.get("route_short_name") or "").strip().upper()
        desc_lower = (r.get("route_desc") or "").strip().lower()
        return not (
            "mikrotrans" in desc_lower
            or "jaklingko" in desc_lower
            or short_upper.startswith("JAK")
        )
    raise ValueError(f"Unknown GTFS tier: {tier!r}")


def _build_gtfs_service_masks(
    calendar_rows: list[dict[str, str]],
    calendar_date_rows: list[dict[str, str]],
    *,
    reference_date: dt_date | None = None,
) -> dict[str, int]:
    """Build 7-bit weekly service_mask from calendar.txt + calendar_dates.txt (1=add, 2=remove)."""
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    ref_ymd = reference_date.strftime("%Y%m%d") if reference_date is not None else None
    from_cal: dict[str, int] = {}
    for r in calendar_rows:
        sid = (r.get("service_id") or "").strip()
        if not sid:
            continue
        if ref_ymd is not None:
            s_date = (r.get("start_date") or "").strip()
            e_date = (r.get("end_date") or "").strip()
            if (len(e_date) == 8 and e_date < ref_ymd) or (len(s_date) == 8 and s_date > ref_ymd):
                continue
        from_cal[sid] = sum(int(r[d]) << i for i, d in enumerate(days))
    added: dict[str, int] = {}
    removed: dict[str, int] = {}

    for r in calendar_date_rows:
        sid = (r.get("service_id") or "").strip()
        raw_date = (r.get("date") or "").strip()
        exc = (r.get("exception_type") or "").strip()
        if not sid or len(raw_date) != 8:
            continue
        wd = dt_date(int(raw_date[:4]), int(raw_date[4:6]), int(raw_date[6:8])).weekday()
        bit = 1 << wd
        if exc == "1":
            added[sid] = added.get(sid, 0) | bit
        elif exc == "2":
            removed[sid] = removed.get(sid, 0) | bit

    all_sids = set(from_cal) | set(added) | set(removed)
    masks: dict[str, int] = {}
    for sid in all_sids:
        if sid in from_cal:
            # Keep weekly calendar intact, adding any extra service days; apply removal only if
            # calendar.txt had 0 for that day or entire service is disabled.
            masks[sid] = from_cal[sid] | added.get(sid, 0)
        else:
            masks[sid] = added.get(sid, 0) & ~removed.get(sid, 0)
    return masks


def read_gtfs(
    path: Path,
    *,
    prefix: str = "",
    tier: str = "all",
    shape_tolerance_m: float = 3.5,
    reference_date: dt_date | None = None,
) -> Data:
    """Read local GTFS (.zip), supporting calendar.txt, calendar_dates.txt, and frequencies.txt."""
    with ZipFile(path) as z:
        def rows(name: str) -> list[dict[str, str]]:
            if name not in z.namelist():
                return []
            return list(csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))))

        calendars = _build_gtfs_service_masks(
            rows("calendar.txt"), rows("calendar_dates.txt"), reference_date=reference_date
        )
        if not any(m > 0 for m in calendars.values()):
            raise ValueError("GTFS calendar.txt or calendar_dates.txt with active service is required")

        routes: list[Data] = []
        route_spec: dict[str, tuple[str, int, float]] = {}
        allowed_raw_route_ids: set[str] = set()
        meta_path = path.parent / "route.json"
        source = route_metadata(json.loads(meta_path.read_bytes()) if meta_path.is_file() else {})
        if source["schedule_provenance"] == "verified_official":
            from scripts.fetch_transjakarta_gtfs import inspect_gtfs_zip

            evidence = inspect_gtfs_zip(path, reference_date or dt_date.today(), source)
            if evidence["schedule_provenance"] != "verified_official":
                raise ValueError("GTFS archive or service validity requires review")
        ns_code = prefix.rstrip(":")
        for r in rows("routes.txt"):
            if not _gtfs_route_included(r, tier):
                continue
            raw_rid = r["route_id"]
            allowed_raw_route_ids.add(raw_rid)
            rid = f"{prefix}{raw_rid}"
            mode_cat, weight, car_cnt, car_len = _classify_gtfs_route(r)
            raw_color = (r.get("route_color") or "").strip().lstrip("#")
            color_hex = f"#{raw_color.upper()}" if re.fullmatch(r"[0-9A-Fa-f]{6}", raw_color) else "#64748B"
            raw_agency = (r.get("agency_id") or "").strip()
            operator_code = ns_code if (raw_agency.lower() in ("", "tije") and ns_code) else (raw_agency or ns_code or "GTFS")
            routes.append(
                dict(
                    **source,
                    route_id=rid,
                    operator_code=operator_code,
                    short_name=r.get("route_short_name") or raw_rid,
                    long_name=r.get("route_long_name") or raw_rid,
                    mode_category=mode_cat,
                    traffic_weight=weight,
                    color_hex=color_hex,
                )
            )
            route_spec[rid] = (mode_cat, car_cnt, car_len)

        stops = [
            dict(
                stop_id=f"{prefix}{r['stop_id']}",
                name=r["stop_name"],
                lon=float(r["stop_lon"]),
                lat=float(r["stop_lat"]),
                default_dwell_s=20,
            )
            for r in rows("stops.txt")
        ]
        stop_by_id = {s["stop_id"]: s for s in stops}
        grouped: dict[str, list[dict[str, str]]] = {}
        for r in rows("stop_times.txt"):
            grouped.setdefault(r["trip_id"], []).append(r)
        shapes: dict[str, list[dict[str, str]]] = {}
        for r in rows("shapes.txt"):
            shapes.setdefault(r["shape_id"], []).append(r)
        freqs_by_trip: dict[str, list[dict[str, str]]] = {}
        for r in rows("frequencies.txt"):
            freqs_by_trip.setdefault(r["trip_id"], []).append(r)

        patterns, trips, times = [], [], []
        signatures: dict[tuple[Any, ...], str] = {}
        pat_prefix = f"{prefix}gtfs" if prefix else "gtfs"

        for t in rows("trips.txt"):
            if t["route_id"] not in allowed_raw_route_ids:
                continue
            mask = calendars.get((t.get("service_id") or "").strip(), 0)
            if not mask:
                continue
            st = sorted(grouped.get(t["trip_id"], []), key=lambda r: int(r["stop_sequence"]))
            if len(st) < 2:
                continue
            ss = [stop_by_id[f"{prefix}{r['stop_id']}"] for r in st]
            rid = f"{prefix}{t['route_id']}"
            sig = (
                rid,
                t.get("direction_id") or "0",
                t.get("shape_id", ""),
                tuple(s["stop_id"] for s in ss),
            )
            if sig not in signatures:
                pid = f"{pat_prefix}:p{len(patterns)}"
                shape = sorted(
                    shapes.get(t.get("shape_id", ""), []),
                    key=lambda r: int(r["shape_pt_sequence"]),
                )
                coords = [(float(r["shape_pt_lon"]), float(r["shape_pt_lat"])) for r in shape]
                if len(coords) < 2:
                    coords = [(s["lon"], s["lat"]) for s in ss]
                if len(coords) > 2 and shape_tolerance_m > 0:
                    coords = simplify_polyline_m(coords, shape_tolerance_m)
                patterns.append(pattern(pid, rid, coords, ss, int(sig[1])))
                signatures[sig] = pid

            base_arr = [_parse_gtfs_seconds(r["arrival_time"]) for r in st]
            base_dep = [max(base_arr[i], _parse_gtfs_seconds(st[i]["departure_time"])) for i in range(len(st))]
            base_start = base_dep[0]
            rel_arr = [a - base_start for a in base_arr]
            rel_dep = [d - base_start for d in base_dep]
            if rel_arr[-1] <= rel_dep[0]:
                continue

            _, car_cnt, car_len = route_spec.get(rid, ("mixed", 1, 12.0))
            base_tid = f"{prefix}{t['trip_id']}"
            freq_rows = freqs_by_trip.get(t["trip_id"])

            if freq_rows:
                # Expand frequencies.txt into concrete trips: base_trip_id@start_sec
                seen_starts: set[int] = set()
                for fr in freq_rows:
                    f_start = _parse_gtfs_seconds(fr["start_time"])
                    f_end = _parse_gtfs_seconds(fr["end_time"])
                    headway = max(1, int(float(fr["headway_secs"])))
                    cur_start = f_start
                    while cur_start <= f_end:
                        if cur_start not in seen_starts:
                            seen_starts.add(cur_start)
                            tid = f"{base_tid}@{cur_start}"
                            t_start = cur_start + rel_dep[0]
                            t_end = cur_start + rel_arr[-1]
                            if t_end <= t_start:
                                cur_start += headway
                                continue
                            trips.append(
                                dict(
                                    trip_id=tid,
                                    route_id=rid,
                                    pattern_id=signatures[sig],
                                    service_mask=mask,
                                    start_sec=t_start,
                                    end_sec=t_end,
                                    train_number=t.get("trip_short_name") or None,
                                    headsign=t.get("trip_headsign") or ss[-1]["name"],
                                    car_count=car_cnt,
                                    car_length_m=car_len,
                                )
                            )
                            times.extend(
                                dict(
                                    trip_id=tid,
                                    stop_seq=i,
                                    arrival_sec=max(0, cur_start + rel_arr[i]),
                                    departure_sec=max(0, cur_start + rel_arr[i], cur_start + rel_dep[i]),
                                )
                                for i in range(len(st))
                            )
                        cur_start += headway
            else:
                trips.append(
                    dict(
                        trip_id=base_tid,
                        route_id=rid,
                        pattern_id=signatures[sig],
                        service_mask=mask,
                        start_sec=base_dep[0],
                        end_sec=base_arr[-1],
                        train_number=t.get("trip_short_name") or None,
                        headsign=t.get("trip_headsign") or ss[-1]["name"],
                        car_count=car_cnt,
                        car_length_m=car_len,
                    )
                )
                times.extend(
                    dict(
                        trip_id=base_tid,
                        stop_seq=i,
                        arrival_sec=base_arr[i],
                        departure_sec=base_dep[i],
                    )
                    for i in range(len(st))
                )

    if tier != "all":
        used_stop_ids = {s["stop_id"] for p in patterns for s in p["stops"]}
        stops = [s for s in stops if s["stop_id"] in used_stop_ids]

    return dict(
        routes=routes,
        stops=stops,
        patterns=patterns,
        trips=trips,
        stop_times=times,
        corridors=[],
        corridor_map=[],
    )


def write_snapshots(data: Data, out: Path, *, compress_brotli: bool = True) -> str:
    out.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    version = hashlib.sha256(encoded).hexdigest()[:16]
    groups = {
        "core": {"routes": data["routes"], "stops": data["stops"]},
        "patterns": {"patterns": data["patterns"]},
        "rest": {k: data[k] for k in ("trips", "stop_times", "corridors", "corridor_map")},
    }
    if "kci_departures" in data:
        groups["kci_departures"] = data["kci_departures"]
    files = {}
    for name, obj in groups.items():
        filename = f"{name}-{version}.json"
        payload = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        (out / filename).write_bytes(payload)
        (out / (filename + ".gz")).write_bytes(gzip.compress(payload, mtime=0))
        if compress_brotli:
            try:
                import brotli
            except ImportError:
                pass
            else:
                (out / (filename + ".br")).write_bytes(brotli.compress(payload))
        files[name] = filename
    manifest = {"version": version, "files": files}
    if data.get("schedule_audit") == "trusted_only":
        manifest["schedule_audit"] = "trusted_only"
    (out / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return version


def locate_with_postgis(data: Data, url: str) -> None:
    """Reproject stops using PostGIS when monotonic; otherwise keep DP monotonic projections."""
    import psycopg

    stops = {s["stop_id"]: s for s in data["stops"]}
    with psycopg.connect(url) as conn:
        for p in data["patterns"]:
            candidates = [
                round(
                    locate_stop(
                        p["coords"],
                        p["cum_dist_m"],
                        (stops[s["stop_id"]]["lon"], stops[s["stop_id"]]["lat"]),
                        conn,
                    ),
                    2,
                )
                for s in p["stops"]
            ]
            is_monotonic = all(
                candidates[i] <= candidates[i + 1] + 1e-6 for i in range(len(candidates) - 1)
            )
            if is_monotonic:
                for s, dist_m in zip(p["stops"], candidates):
                    s["stop_dist_m"] = dist_m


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
    print(
        f"Snapshot {version}: {len(data['routes'])} routes, {len(data['stops'])} stops, "
        f"{len(data['trips'])} trips -> {args.output}"
    )


if __name__ == "__main__":
    main()
