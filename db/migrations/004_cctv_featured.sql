ALTER TABLE cctv_cameras
    ADD COLUMN IF NOT EXISTS featured boolean NOT NULL DEFAULT true;
