-- Ingest, slice I-8 as built, review 1.
-- What a refresh was asked for, recorded when it is pinned: `--full`, and the scope that
-- bounds its reanalysis. Its plan is made from these, whichever command walks it later.
ALTER TABLE ingestion_runs ADD COLUMN refresh_asked jsonb;
-- A review operation is bound to its review in the transaction that creates it.
ALTER TABLE ingest_refresh_operations ADD COLUMN review_id uuid;
-- A part changed by an earlier refresh's reanalysis keeps that change, with the
-- resolution, its call and the snapshot it was made at, through every later carry.
ALTER TABLE ingest_behaviour_parts ADD COLUMN resolution jsonb;
