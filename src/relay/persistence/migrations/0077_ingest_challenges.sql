-- Ingest, slice I-9 (C-6): the Product Owner's challenges of claims. A challenge is of a
-- claim's occurrence (the claim, its run, the version selected if any) and belongs to
-- the claim's lineage (the first claim of its `carried_from` chain), so that every
-- carried copy has it. Its investigation, by a counterpart, is owed, bound to a review,
-- answered, or not reviewed. Its resolution is the Product Owner's, bound to the
-- revision shown when it was prepared.
CREATE TABLE ingest_challenges (
    challenge_id   uuid PRIMARY KEY,
    project_id     text NOT NULL REFERENCES projects,
    lineage        uuid NOT NULL REFERENCES ingest_claims,
    claim_id       uuid NOT NULL REFERENCES ingest_claims,
    run_id         uuid NOT NULL REFERENCES ingestion_runs,
    version        integer,
    reason         text NOT NULL,
    counterevidence jsonb NOT NULL,
    investigate    text NOT NULL,
    settled_by     text NOT NULL,
    provider       text,
    state          text NOT NULL DEFAULT 'open' CHECK (state IN (
        'open', 'upheld', 'dismissed', 'acknowledged')),
    resolution     jsonb,
    investigation  jsonb NOT NULL,
    review_id      uuid REFERENCES ingest_reviews,
    revision       integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    made_by        text NOT NULL,
    request_id     text NOT NULL,
    receipt        jsonb NOT NULL,
    made_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    revised_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, request_id)
);
CREATE INDEX ingest_challenges_of_lineage ON ingest_challenges (lineage);
CREATE UNIQUE INDEX one_challenge_a_review ON ingest_challenges (review_id) WHERE review_id IS NOT NULL;
