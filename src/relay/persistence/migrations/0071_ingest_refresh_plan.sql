-- Ingest, slice I-8, step 2: a refresh's plan. Each operation has a stable identity,
-- what it was shown (its input digest), its state, and the call, review or execution it
-- became, recorded in the transaction that admitted or reserved that.
CREATE TABLE ingest_refresh_operations (
    operation_id  uuid PRIMARY KEY,
    run_id        uuid NOT NULL REFERENCES ingestion_runs,
    plan_id       uuid NOT NULL,
    position      integer NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('reanalyse', 'review', 'verify', 'publish')),
    target        jsonb NOT NULL,
    input_digest  text NOT NULL,
    state         text NOT NULL DEFAULT 'planned' CHECK (state IN (
        'planned', 'done', 'consumed_no_result', 'skipped')),
    call_id       uuid,
    execution_id  uuid,
    outcome       jsonb,
    -- Earlier attempts of it, each kept with its call and why it gave nothing.
    attempts      jsonb NOT NULL DEFAULT '[]',
    updated_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (plan_id, position)
);
CREATE INDEX ingest_refresh_operations_of ON ingest_refresh_operations (run_id);
ALTER TABLE ingestion_runs ADD COLUMN refresh_plan uuid;
-- A refresh reconciled after its baseline was displaced names the one it replaces.
ALTER TABLE ingestion_runs ADD COLUMN reconciles uuid REFERENCES ingestion_runs;
