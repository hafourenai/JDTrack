"""PostGIS import and startup reads. No database access is needed in the tick loop."""
import json
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.schedule import SNAPSHOT_PREFIXES, SOURCE_FIELDS, route_metadata


def line(coords: list) -> str:
    return "LINESTRING(" + ",".join(f"{x} {y}" for x, y in coords) + ")"


def point(lon: float, lat: float) -> str:
    return f"POINT({lon} {lat})"


def import_data(url: str, data: dict[str, Any]) -> None:
    """Insert a fixture/feed in one transaction. IDs must be unique across imports."""
    if any(t.get("service_date") is not None for t in data["trips"]) or any(
        r.get("schedule_provenance") in SNAPSHOT_PREFIXES for r in data["routes"]
    ):
        raise ValueError("Date-specific schedule overlays require snapshot mode; DB import is not supported")
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        columns = ("route_id", "operator_code", "short_name", "long_name", "mode_category",
                   "traffic_weight", "color_hex", "schedule_provenance", *SOURCE_FIELDS)
        routes = [{**r, **route_metadata(r)} for r in data["routes"]]
        cur.executemany(
            f"INSERT INTO transit_routes ({', '.join(columns)}) VALUES "
            f"({', '.join(['%s'] * len(columns))}) ON CONFLICT DO NOTHING",
            [tuple(r[k] for k in columns) for r in routes],
        )
        cur.executemany("""INSERT INTO transit_stops VALUES
            (%s,%s,ST_GeomFromText(%s,4326),%s) ON CONFLICT DO NOTHING""",
            [(s["stop_id"], s["name"], point(s["lon"], s["lat"]), s["default_dwell_s"]) for s in data["stops"]])
        cur.executemany("""INSERT INTO transit_patterns VALUES
            (%s,%s,%s,ST_GeomFromText(%s,4326),%s,%s,%s) ON CONFLICT DO NOTHING""",
            [(p["pattern_id"], p["route_id"], p["direction_id"], line(p["coords"]),
              p["total_length_m"], Jsonb(p["coords"]), p["cum_dist_m"]) for p in data["patterns"]])
        cur.executemany("""INSERT INTO transit_pattern_stops VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING""", [(p["pattern_id"], s["stop_seq"], s["stop_id"],
            s["stop_dist_m"], s["dwell_sec"]) for p in data["patterns"] for s in p["stops"]])
        cur.executemany("""INSERT INTO transit_trips
            (trip_id, route_id, pattern_id, service_mask, start_sec, end_sec,
             train_number, headsign, car_count, car_length_m)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (trip_id) DO UPDATE SET
                route_id = EXCLUDED.route_id,
                pattern_id = EXCLUDED.pattern_id,
                service_mask = EXCLUDED.service_mask,
                start_sec = EXCLUDED.start_sec,
                end_sec = EXCLUDED.end_sec,
                train_number = EXCLUDED.train_number,
                headsign = EXCLUDED.headsign,
                car_count = EXCLUDED.car_count,
                car_length_m = EXCLUDED.car_length_m""",
            [(t["trip_id"], t["route_id"], t["pattern_id"], t["service_mask"],
              t["start_sec"], t["end_sec"], t.get("train_number"), t.get("headsign"),
              int(t.get("car_count", 1)), float(t.get("car_length_m", 20.0))) for t in data["trips"]])
        cur.executemany("""INSERT INTO transit_stop_times VALUES (%s,%s,%s,%s)
            ON CONFLICT DO NOTHING""", [(t["trip_id"], t["stop_seq"], t["arrival_sec"],
            t["departure_sec"]) for t in data["stop_times"]])
        cur.executemany("""INSERT INTO traffic_corridors VALUES
            (%s,%s,%s,ST_GeomFromText(%s,4326),ST_GeomFromText(%s,4326),
             ST_GeomFromText(%s,4326),%s,%s) ON CONFLICT DO NOTHING""",
            [(c["corridor_id"], c["name"], c["zone"], line(c["coords"]), point(*c["coords"][0]),
              point(*c["coords"][-1]), c["freeflow_speed_mps"], c["typical_speed_mps"]) for c in data["corridors"]])
        cur.executemany("""INSERT INTO pattern_corridor_map VALUES (%s,%s,%s,%s)
            ON CONFLICT DO NOTHING""", [(m["pattern_id"], m["start_dist_m"], m["end_dist_m"],
            m["corridor_id"]) for m in data["corridor_map"]])


def load_data(url: str, weekday: int | None = None) -> dict[str, Any]:
    with psycopg.connect(url, row_factory=dict_row) as conn:
        def query(sql: str, params: tuple = ()) -> list[dict]:
            return list(conn.execute(sql, params).fetchall())
        routes = query("SELECT * FROM transit_routes")
        for route in routes:
            for key in ("source_effective_from", "source_effective_until", "source_retrieved_at"):
                if route.get(key) is not None:
                    route[key] = route[key].isoformat()
        patterns = query("SELECT pattern_id, route_id, direction_id, coords_json AS coords, cum_dist_m, total_length_m FROM transit_patterns")
        stops = query("SELECT * FROM transit_pattern_stops ORDER BY pattern_id, stop_seq")
        by_id: dict[str, list] = {}
        for s in stops:
            by_id.setdefault(s["pattern_id"], []).append(s)
        for p in patterns:
            p["stops"] = by_id.get(p["pattern_id"], [])
        trips = query("SELECT * FROM transit_trips" if weekday is None else
                      "SELECT * FROM transit_trips WHERE (service_mask & %s) <> 0",
                      () if weekday is None else (1 << weekday,))
        return dict(routes=routes,
                    stops=query("SELECT stop_id, name, ST_X(geom) AS lon, ST_Y(geom) AS lat, default_dwell_s FROM transit_stops"),
                    patterns=patterns, trips=trips,
                    stop_times=query("SELECT * FROM transit_stop_times ORDER BY trip_id, stop_seq"),
                    corridors=query("SELECT corridor_id, name, zone, freeflow_speed_mps, typical_speed_mps FROM traffic_corridors"),
                    corridor_map=query("SELECT * FROM pattern_corridor_map ORDER BY pattern_id, start_dist_m"))


def load_corridors(url: str) -> list[dict]:
    with psycopg.connect(url, row_factory=dict_row) as conn:
        return list(
            conn.execute(
                "SELECT corridor_id, name, zone, freeflow_speed_mps, typical_speed_mps, "
                "ST_Y(sample_origin) AS start_lat, ST_X(sample_origin) AS start_lon, "
                "ST_Y(sample_dest) AS end_lat, ST_X(sample_dest) AS end_lon "
                "FROM traffic_corridors"
            ).fetchall()
        )
