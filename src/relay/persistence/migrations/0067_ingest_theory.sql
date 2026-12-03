-- Relay Ingest, slice I-7: published theories, readiness, and the handoff check.
-- A theory version is an immutable record of what Relay holds of a project at one
-- moment, from one run, with readiness as it was assessed. One is accepted a project.
CREATE TABLE ingest_theories (
    theory_id         uuid PRIMARY KEY,
    project_id        text NOT NULL,
    run_id            uuid NOT NULL REFERENCES ingestion_runs,
    -- Allocated when it is accepted. A candidate that was not has none.
    version           integer,
    state             text NOT NULL CHECK (state IN (
        'accepted', 'failed', 'superseded', 'not_of_the_trunk', 'trunk_not_established')),
    -- A digest of everything it was built from: publication is idempotent on it.
    input_identity    text NOT NULL,
    based_on          uuid REFERENCES ingest_theories,
    content           jsonb,
    digest            text,
    reasons           jsonb NOT NULL DEFAULT '[]',
    trunk_observation jsonb,
    files             jsonb,
    made_at           timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, version)
);
CREATE INDEX ingest_theories_of_project ON ingest_theories (project_id, made_at);

CREATE TABLE ingest_accepted_theory (
    project_id text PRIMARY KEY,
    theory_id  uuid NOT NULL REFERENCES ingest_theories
);

-- What a verification export held, by its identity: so that a path can be credited to
-- an execution of it later (I-7-R3.6).
CREATE TABLE ingest_verify_exports (
    run_id   uuid NOT NULL REFERENCES ingestion_runs,
    identity text NOT NULL,
    manifest jsonb NOT NULL,
    PRIMARY KEY (run_id, identity)
);

-- The non-mutating check before maintenance work: what was established, one capability
-- at a time, on what runtime and configuration, and when.
CREATE TABLE ingest_handoff_checks (
    check_id             uuid PRIMARY KEY,
    run_id               uuid NOT NULL REFERENCES ingestion_runs,
    project_id           text NOT NULL,
    commit_hash          text NOT NULL,
    findings             jsonb NOT NULL,
    configuration_digest text NOT NULL,
    remote_commit        text,
    checked_at           timestamptz NOT NULL DEFAULT clock_timestamp(),
    valid_until          timestamptz NOT NULL
);

-- A reproducible failing baseline is a question of its own, and accepting it as a known
-- limitation is an effect of its own: no other answer satisfies the gate (I-7-R3.5).
ALTER TABLE ingest_questions DROP CONSTRAINT ingest_questions_subject_kind_check;
ALTER TABLE ingest_questions ADD CONSTRAINT ingest_questions_subject_kind_check
    CHECK (subject_kind IN ('part', 'claim', 'challenge', 'request', 'baseline'));
ALTER TABLE ingest_decisions ADD COLUMN accepts_limitation boolean NOT NULL DEFAULT false;
