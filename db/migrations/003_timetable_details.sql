ALTER TABLE transit_trips
    ADD COLUMN IF NOT EXISTS train_number text,
    ADD COLUMN IF NOT EXISTS headsign text,
    ADD COLUMN IF NOT EXISTS car_count smallint NOT NULL DEFAULT 1 CHECK (car_count >= 1),
    ADD COLUMN IF NOT EXISTS car_length_m real NOT NULL DEFAULT 20.0 CHECK (car_length_m > 0);
