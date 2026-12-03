-- Relay Ingest, slice I-6: reviews of claims by a counterpart. A review is of named
-- claims of one run, in rounds. A round has attempts, each one ingestion call with its
-- own immutable manifest of what was sent; only the attempt that is owed settles its
-- round. Reaching the limit of rounds is never acceptance.
CREATE TABLE ingest_reviews (
    review_id         uuid PRIMARY KEY,
    run_id            uuid NOT NULL REFERENCES ingestion_runs,
    project_id        text NOT NULL,
    round_cap         integer NOT NULL CHECK (round_cap BETWEEN 1 AND 3),
    requirement       text NOT NULL CHECK (requirement IN ('required', 'optional')),
    claims            jsonb NOT NULL,
    -- A decision of the Product Owner's this review carries to its reviewer, as shown.
    informed_by       uuid REFERENCES ingest_decisions,
    state             text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'ended', 'blocked')),
    ended_as          text,
    rounds_settled    integer NOT NULL DEFAULT 0,
    made_by           text NOT NULL,
    made_at           timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE ingest_review_attempts (
    attempt_id      uuid PRIMARY KEY,
    review_id       uuid NOT NULL REFERENCES ingest_reviews,
    round           integer NOT NULL,
    attempt         integer NOT NULL,
    reviewer        text NOT NULL,
    call_id         uuid REFERENCES ingest_calls,
    manifest        jsonb NOT NULL,
    manifest_digest text NOT NULL,
    -- The one attempt of its round whose reply may settle it.
    owed            boolean NOT NULL DEFAULT true,
    settled         boolean NOT NULL DEFAULT false,
    receipt         jsonb,
    made_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (review_id, round, attempt)
);
CREATE UNIQUE INDEX one_owed_attempt_a_review ON ingest_review_attempts (review_id) WHERE owed;

-- What a reviewer said of one claim in one attempt, and what became of saying it.
CREATE TABLE ingest_review_verdicts (
    attempt_id uuid NOT NULL REFERENCES ingest_review_attempts,
    claim_id   uuid NOT NULL REFERENCES ingest_claims,
    verdict    text,
    statement  text,
    outcome    text NOT NULL,
    PRIMARY KEY (attempt_id, claim_id)
);

-- A challenge, or a request for information, with an identity of its own.
CREATE TABLE ingest_review_items (
    item_id         uuid PRIMARY KEY,
    review_id       uuid NOT NULL REFERENCES ingest_reviews,
    claim_id        uuid NOT NULL REFERENCES ingest_claims,
    kind            text NOT NULL CHECK (kind IN ('challenge', 'request')),
    raised_by       uuid NOT NULL REFERENCES ingest_review_attempts,
    statement       text NOT NULL,
    investigation   text NOT NULL,
    resolution      text NOT NULL,
    -- Citations the reviewer gave against the claim, each checked against what its
    -- attempt supplied. Evidence of its own, attributed to the reviewer.
    counterevidence jsonb NOT NULL,
    state           text NOT NULL CHECK (state IN (
        'open', 'responded', 'rebuttal accepted', 'informed', 'conceded', 'escalated',
        'answered by the Product Owner')),
    response        jsonb,
    question_id     uuid REFERENCES ingest_questions
);

CREATE TABLE ingest_review_responses (
    response_id   uuid PRIMARY KEY,
    review_id     uuid NOT NULL REFERENCES ingest_reviews,
    digest        text NOT NULL,
    handed_in_by  text NOT NULL,
    sent_to       jsonb NOT NULL,
    receipt       jsonb NOT NULL,
    received_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (review_id, digest)
);

ALTER TABLE ingest_calls DROP CONSTRAINT ingest_calls_stage_check;
ALTER TABLE ingest_calls ADD CONSTRAINT ingest_calls_stage_check
    CHECK (stage IN ('architecture', 'behaviour', 'review'));
