-- Ingest, slice I-8, step 3: reanalysis that resolves what a refresh left unresolved.

-- The parts a behaviour call on a refresh run was given to resolve: each by its
-- identity, the digest of the words given (or that none were), and the calls and people
-- its words rest on, which become part of the disclosure history of what the call
-- returns (I-8-R3.2). Recorded when the call is admitted.
ALTER TABLE ingest_calls ADD COLUMN targets jsonb;

-- What a reply said should become of a stale or doubtful record: a claim replaced, or a
-- part confirmed, revised or retired. Staged until its stage has ended; then applied,
-- or contested by another reply about the same record (I-8-R3.4).
CREATE TABLE ingest_resolutions (
    resolution_id uuid PRIMARY KEY,
    run_id        uuid NOT NULL REFERENCES ingestion_runs,
    call_id       uuid NOT NULL,
    stage         text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('claim', 'part')),
    -- The record it is about: a claim's identity, or a part as behaviour, kind, position.
    subject       jsonb NOT NULL,
    subject_key   text NOT NULL,
    action        text NOT NULL CHECK (action IN ('replace', 'confirm', 'revise', 'retire')),
    text          text,
    -- The claims, recorded from the same reply, that it rests on.
    claims        jsonb NOT NULL,
    state         text NOT NULL DEFAULT 'staged'
        CHECK (state IN ('staged', 'applied', 'contested', 'rejected')),
    reason        text,
    -- What the record was before it was applied: kept as history.
    before        jsonb,
    recorded_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (call_id, subject_key)
);
CREATE INDEX ingest_resolutions_of ON ingest_resolutions (run_id, state);

-- A contest between two replies about one record is a question for the Product Owner.
ALTER TABLE ingest_questions DROP CONSTRAINT ingest_questions_subject_kind_check;
ALTER TABLE ingest_questions ADD CONSTRAINT ingest_questions_subject_kind_check
    CHECK (subject_kind IN ('part', 'claim', 'challenge', 'request', 'baseline', 'contest'));
