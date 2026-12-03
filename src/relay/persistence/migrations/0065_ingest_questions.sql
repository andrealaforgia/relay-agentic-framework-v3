-- Relay Ingest, slice I-6: questions for the Product Owner, and their decisions. A
-- question is of something recorded that is unresolved, and is durable from the moment
-- it is made. A decision is the Product Owner's, kept apart from claims and their
-- evidence: it is not evidence of what the code does.
CREATE TABLE ingest_questions (
    question_id  uuid PRIMARY KEY,
    run_id       uuid NOT NULL REFERENCES ingestion_runs,
    project_id   text NOT NULL,
    -- What it is about, by kind and identity. One question a subject, whatever its
    -- prompt says.
    subject_kind text NOT NULL CHECK (subject_kind IN ('part', 'claim', 'challenge', 'request')),
    subject_key  text NOT NULL,
    subject      jsonb NOT NULL,
    prompt       text NOT NULL,
    reason       text NOT NULL,
    consequence  text NOT NULL,
    scopes       jsonb NOT NULL,
    priority     integer NOT NULL,
    asked_by     text NOT NULL,
    asked_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, subject_key)
);

-- Each answer is a revision. The latest is the one in force; every earlier one is kept.
CREATE TABLE ingest_decisions (
    decision_id    uuid PRIMARY KEY,
    question_id    uuid NOT NULL REFERENCES ingest_questions,
    revision       integer NOT NULL CHECK (revision > 0),
    kind           text NOT NULL CHECK (kind IN (
        'answered', 'deferred', 'unknown', 'not_applicable')),
    text           text,
    -- For a question of a part of a behaviour: the claim that states the intended rule.
    intended_claim uuid REFERENCES ingest_claims,
    affected       jsonb NOT NULL,
    decided_by     text NOT NULL,
    decided_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (question_id, revision)
);

-- What readers see is versioned by what changed it: a decision, or a review.
ALTER TABLE ingest_claim_revisions DROP CONSTRAINT ingest_claim_revisions_cause_check;
ALTER TABLE ingest_claim_revisions ADD CONSTRAINT ingest_claim_revisions_cause_check
    CHECK (cause IN ('proposal', 'forget', 'rendering', 'decision', 'review'));
