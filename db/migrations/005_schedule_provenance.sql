BEGIN;
ALTER TABLE transit_routes
    ADD COLUMN IF NOT EXISTS schedule_provenance text NOT NULL DEFAULT 'synthetic_estimate'
        CHECK (schedule_provenance IN ('synthetic_estimate','verified_official','headway_only','gtfs_unverified')),
    ADD COLUMN IF NOT EXISTS source_label text,
    ADD COLUMN IF NOT EXISTS source_url text,
    ADD COLUMN IF NOT EXISTS source_retrieved_at date,
    ADD COLUMN IF NOT EXISTS source_effective_from date,
    ADD COLUMN IF NOT EXISTS source_effective_until date,
    ADD COLUMN IF NOT EXISTS source_sha256 text CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    ADD COLUMN IF NOT EXISTS license text,
    ADD COLUMN IF NOT EXISTS attribution text;
UPDATE transit_routes SET schedule_provenance = 'gtfs_unverified',
    source_label = 'GTFS TransJakarta', source_url = 'https://ppid.transjakarta.co.id/informasi/berkala',
    license = 'CC BY 4.0', attribution = 'PT Transportasi Jakarta'
WHERE route_id LIKE 'TJ:%' AND schedule_provenance = 'synthetic_estimate' AND source_label IS NULL;
COMMIT;
