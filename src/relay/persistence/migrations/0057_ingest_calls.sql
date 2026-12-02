-- Relay Ingest, slice I-3, step 3 (D-33): an ingestion call. Its own kind of call, like a
-- session turn: a row of its own, admitted under the project's gate lock, drawing on the
-- project's budget and on its run's allowance, and made by the process that was asked.
CREATE TABLE ingest_calls (
    call_id            uuid PRIMARY KEY,
    run_id             uuid NOT NULL REFERENCES ingestion_runs,
    project_id         text NOT NULL REFERENCES projects,
    stage              text NOT NULL CHECK (stage = 'architecture'),
    role               text NOT NULL,
    -- intended: admitted, and owned or abandoned. returned: a reply recorded and
    -- charged, not yet a proposal. applied: its proposal judged and recorded. unusable:
    -- a reply that cannot become a proposal. gave_nothing: it ended with no usable
    -- reply. not_started: admitted, and nothing launched. uncertain: nobody knows how
    -- it ended.
    state              text NOT NULL DEFAULT 'intended' CHECK (state IN (
        'intended', 'returned', 'applied', 'unusable', 'gave_nothing', 'not_started',
        'uncertain')),
    -- Who may still act for it: written at admission, and required by every later write
    -- of its caller. Null once recovery has taken the call, or it has ended.
    owner              uuid,
    scopes             jsonb NOT NULL,
    provider           text NOT NULL,
    model              text NOT NULL,
    definition         jsonb NOT NULL,
    -- What authorised the disclosure, read in the admitting transaction.
    approval_revision  integer NOT NULL,
    boundary_pass      uuid NOT NULL,
    boundary_digest    text NOT NULL,
    remote_policy      text NOT NULL,
    briefing_digest    text NOT NULL,
    package_digest     text NOT NULL,
    package_bytes      integer NOT NULL,
    -- Which process the provider is, once launched: its group, and when the operating
    -- system says it started, so that a process that outlives its caller is known for
    -- this one and no other.
    process_group      integer,
    process_started    text,
    reply              jsonb,
    reason             text,
    usage              jsonb,
    provider_cost_usd  numeric,
    estimated_cost_usd numeric,
    price_table        text,
    envelope           jsonb,
    proposal_id        uuid REFERENCES ingest_proposals,
    started_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
    gives_up_at        timestamptz NOT NULL,
    ended_at           timestamptz,
    CHECK ((state = 'intended') = (ended_at IS NULL))
);
-- One live call a run.
CREATE UNIQUE INDEX one_live_ingest_call_a_run ON ingest_calls (run_id) WHERE state = 'intended';
CREATE INDEX ingest_calls_of_project ON ingest_calls (project_id, started_at);

-- What a call was given, file by file, and what it was not and why. The operator's
-- record in full; a model is told only counts by reason.
CREATE TABLE ingest_call_files (
    call_id  uuid NOT NULL REFERENCES ingest_calls,
    path     text NOT NULL,
    given    boolean NOT NULL,
    -- For a file given: the content the inventory recorded, the digest of the bytes
    -- actually given, and whether masking changed them.
    identity text,
    digest   text,
    redacted boolean,
    -- For a file not given: why.
    reason   text,
    PRIMARY KEY (call_id, path),
    CHECK (given = (reason IS NULL))
);

-- A model's proposal is its call's, whatever its bytes: one receipt a call, and two
-- calls that return the same claims are two proposals. An operator's is still one a
-- run and digest.
ALTER TABLE ingest_proposals ADD COLUMN origin_call uuid REFERENCES ingest_calls;
ALTER TABLE ingest_proposals DROP CONSTRAINT ingest_proposals_run_id_digest_key;
CREATE UNIQUE INDEX one_proposal_an_operator_document
    ON ingest_proposals (run_id, digest) WHERE origin_call IS NULL;
CREATE UNIQUE INDEX one_proposal_a_call ON ingest_proposals (origin_call) WHERE origin_call IS NOT NULL;
