CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS transit_routes (
    route_id text PRIMARY KEY,
    operator_code text NOT NULL,
    short_name text NOT NULL,
    long_name text NOT NULL,
    mode_category text NOT NULL CHECK (mode_category IN ('rail','brt','mixed')),
    traffic_weight real NOT NULL CHECK (traffic_weight BETWEEN 0 AND 1),
    color_hex text NOT NULL CHECK (color_hex ~ '^#[0-9A-Fa-f]{6}$')
);
CREATE TABLE IF NOT EXISTS transit_patterns (
    pattern_id text PRIMARY KEY,
    route_id text NOT NULL REFERENCES transit_routes,
    direction_id integer NOT NULL,
    geom geometry(LineString,4326) NOT NULL,
    total_length_m double precision NOT NULL CHECK (total_length_m > 0),
    coords_json jsonb NOT NULL,
    cum_dist_m double precision[] NOT NULL
);
CREATE INDEX IF NOT EXISTS transit_patterns_geom_idx ON transit_patterns USING gist (geom);
CREATE TABLE IF NOT EXISTS transit_stops (
    stop_id text PRIMARY KEY,
    name text NOT NULL,
    geom geometry(Point,4326) NOT NULL,
    default_dwell_s integer NOT NULL DEFAULT 20 CHECK (default_dwell_s >= 0)
);
CREATE INDEX IF NOT EXISTS transit_stops_geom_idx ON transit_stops USING gist (geom);
CREATE TABLE IF NOT EXISTS transit_pattern_stops (
    pattern_id text NOT NULL REFERENCES transit_patterns,
    stop_seq integer NOT NULL CHECK (stop_seq >= 0),
    stop_id text NOT NULL REFERENCES transit_stops,
    stop_dist_m double precision NOT NULL CHECK (stop_dist_m >= 0),
    dwell_sec integer NOT NULL CHECK (dwell_sec >= 0),
    PRIMARY KEY (pattern_id, stop_seq)
);
CREATE TABLE IF NOT EXISTS transit_trips (
    trip_id text PRIMARY KEY,
    route_id text NOT NULL REFERENCES transit_routes,
    pattern_id text NOT NULL REFERENCES transit_patterns,
    service_mask smallint NOT NULL CHECK (service_mask BETWEEN 1 AND 127),
    start_sec integer NOT NULL CHECK (start_sec >= 0),
    end_sec integer NOT NULL CHECK (end_sec > start_sec)
);
CREATE INDEX IF NOT EXISTS transit_trips_time_idx ON transit_trips (start_sec, end_sec);
CREATE TABLE IF NOT EXISTS transit_stop_times (
    trip_id text NOT NULL REFERENCES transit_trips,
    stop_seq integer NOT NULL CHECK (stop_seq >= 0),
    arrival_sec integer NOT NULL CHECK (arrival_sec >= 0),
    departure_sec integer NOT NULL CHECK (departure_sec >= arrival_sec),
    PRIMARY KEY (trip_id, stop_seq)
);
CREATE TABLE IF NOT EXISTS traffic_corridors (
    corridor_id text PRIMARY KEY,
    name text NOT NULL,
    zone text NOT NULL,
    geom geometry(LineString,4326) NOT NULL,
    sample_origin geometry(Point,4326) NOT NULL,
    sample_dest geometry(Point,4326) NOT NULL,
    freeflow_speed_mps real NOT NULL CHECK (freeflow_speed_mps > 0),
    typical_speed_mps real[] NOT NULL CHECK (array_ndims(typical_speed_mps) = 1 AND cardinality(typical_speed_mps) = 24)
);
CREATE INDEX IF NOT EXISTS traffic_corridors_geom_idx ON traffic_corridors USING gist (geom);
CREATE TABLE IF NOT EXISTS pattern_corridor_map (
    pattern_id text NOT NULL REFERENCES transit_patterns,
    start_dist_m double precision NOT NULL CHECK (start_dist_m >= 0),
    end_dist_m double precision NOT NULL CHECK (end_dist_m > start_dist_m),
    corridor_id text NOT NULL REFERENCES traffic_corridors,
    PRIMARY KEY (pattern_id, start_dist_m, corridor_id)
);
