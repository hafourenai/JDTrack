CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS cctv_providers (
    provider_id text PRIMARY KEY,
    name text NOT NULL,
    source_type text NOT NULL CHECK (source_type IN ('kemenhub','atcs_dishub','toll_operator','other')),
    cors_policy text NOT NULL DEFAULT 'unknown',
    referer_required boolean NOT NULL DEFAULT false,
    tos_note text NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cctv_cameras (
    camera_id text PRIMARY KEY,
    provider_id text NOT NULL REFERENCES cctv_providers(provider_id),
    name text NOT NULL,
    corridor text NOT NULL,
    zone text NOT NULL,
    geom geometry(Point, 4326) NOT NULL,
    bearing real CHECK (bearing IS NULL OR (bearing >= 0 AND bearing < 360)),
    delivery_mode text NOT NULL CHECK (delivery_mode IN ('direct','proxy_snapshot','proxy_hls','embed')),
    stream_type text NOT NULL CHECK (stream_type IN ('hls','snapshot')),
    upstream_stream_url text,
    upstream_snapshot_url text,
    referer_header text,
    poll_ttl_sec smallint NOT NULL DEFAULT 8 CHECK (poll_ttl_sec BETWEEN 1 AND 300),
    enabled boolean NOT NULL DEFAULT true,
    featured boolean NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS cctv_cameras_geom_idx ON cctv_cameras USING gist (geom);
CREATE INDEX IF NOT EXISTS cctv_cameras_zone_enabled_idx ON cctv_cameras (zone) WHERE enabled = true;
