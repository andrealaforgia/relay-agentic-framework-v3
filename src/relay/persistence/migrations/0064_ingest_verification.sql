-- Relay Ingest, slice I-5: a safe test baseline. A command is proposed, granted by the
-- Product Owner, and executed in a container against an export of the run's commit.
CREATE TABLE ingest_verify_proposals (
    proposal_id uuid PRIMARY KEY,
    run_id      uuid NOT NULL REFERENCES ingestion_runs,
    project_id  text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('rule', 'person')),
    rule        text,
    -- An argv, never a shell line; and the directory of the checkout it is run in.
    argv        jsonb NOT NULL,
    directory   text NOT NULL,
    -- What a rule recognised that it needs; and whether anything else is known.
    needs       jsonb NOT NULL,
    cited       jsonb,
    digest      text NOT NULL,
    proposed_by text NOT NULL,
    proposed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, digest)
);

-- A grant is a revision: every change is a new one. It is of one proposal, one export,
-- one image and one limit of time, for a number of executions, until a stated time.
CREATE TABLE ingest_verify_grants (
    proposal_id     uuid NOT NULL REFERENCES ingest_verify_proposals,
    revision        integer NOT NULL CHECK (revision > 0),
    standing        text NOT NULL CHECK (standing IN ('in_force', 'withdrawn')),
    timeout_seconds integer,
    uses            integer,
    used            integer NOT NULL DEFAULT 0,
    export_identity text,
    image           text,
    until           timestamptz,
    stated_by       text NOT NULL,
    stated_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (proposal_id, revision)
);

-- One execution, from before anything is written for it. What the engine said of how it
-- ended, what was captured and what was made of that are kept apart.
CREATE TABLE ingest_verifications (
    execution_id      uuid PRIMARY KEY,
    run_id            uuid NOT NULL REFERENCES ingestion_runs,
    project_id        text NOT NULL,
    proposal_id       uuid NOT NULL REFERENCES ingest_verify_proposals,
    grant_revision    integer NOT NULL,
    state             text NOT NULL CHECK (state IN (
        'staging', 'staged', 'admitted', 'created', 'started', 'ended')),
    -- Who may still act for it, and where: the host, the process and when it began; the
    -- engine; and the directory its export is in.
    owner_token       uuid,
    owner_host        text NOT NULL,
    owner_pid         integer NOT NULL,
    owner_started     text NOT NULL,
    engine_id         text,
    workspace         text NOT NULL,
    timer_container   text NOT NULL,
    subject_container text NOT NULL,
    image             text NOT NULL,
    timeout_seconds   integer NOT NULL,
    export_identity   text NOT NULL,
    argv              jsonb NOT NULL,
    directory         text NOT NULL,
    -- As the engine reported the created container, before it was started.
    policy            jsonb,
    -- How it ended: launched or not, what the engine says of the subject and the timer.
    ended_as          text,
    reason            text,
    facts             jsonb,
    stdout            jsonb,
    stderr            jsonb,
    report            jsonb,
    diagnostics       jsonb,
    cleanup_owed      boolean NOT NULL DEFAULT false,
    reserved_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at        timestamptz,
    ended_at          timestamptz,
    CHECK ((state = 'ended') = (ended_at IS NOT NULL))
);
-- One unfinished execution a run: nothing new is reserved until it is settled.
CREATE UNIQUE INDEX one_unfinished_verification_a_run ON ingest_verifications (run_id)
    WHERE state <> 'ended';
CREATE INDEX ingest_verifications_of_project ON ingest_verifications (project_id, reserved_at);
