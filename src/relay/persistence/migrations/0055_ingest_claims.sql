-- Relay Ingest, slice I-2: what is claimed about a snapshot, and what each claim cites.
-- Nothing is recorded as citing a location Relay has not itself checked.

-- A state of what a run's claims show. It advances when a proposal is judged and when
-- the run's kept bytes are forgotten. Each has one digest: that of its `claims.md`,
-- recorded when the revision is made and before any file is written.
ALTER TABLE ingestion_runs ADD COLUMN claims_revision integer NOT NULL DEFAULT 0;

-- How a run's projections are rendered. 1: as runs were before this, an instant as the
-- session gave it. 2: every instant in UTC. A run keeps the format it was recorded
-- with, so that what was published for it can be made again byte for byte.
ALTER TABLE ingestion_runs ADD COLUMN projection_format integer NOT NULL DEFAULT 1;

CREATE TABLE ingest_proposals (
    proposal_id  uuid PRIMARY KEY,
    run_id       uuid NOT NULL REFERENCES ingestion_runs,
    -- Of the bytes handed in: the same bytes for the same run are one proposal.
    digest       text NOT NULL,
    handed_in_by text NOT NULL,
    received_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    revision     integer NOT NULL,
    -- What was decided, as it was told to whoever handed it in.
    receipt      jsonb NOT NULL,
    UNIQUE (run_id, digest)
);

CREATE TABLE ingest_claim_revisions (
    run_id      uuid NOT NULL REFERENCES ingestion_runs,
    revision    integer NOT NULL CHECK (revision > 0),
    cause       text NOT NULL CHECK (cause IN ('proposal', 'forget')),
    proposal_id uuid REFERENCES ingest_proposals,
    digest      text NOT NULL,
    made_at     timestamptz NOT NULL,
    PRIMARY KEY (run_id, revision)
);

CREATE TABLE ingest_claims (
    claim_id             uuid PRIMARY KEY,
    run_id               uuid NOT NULL REFERENCES ingestion_runs,
    proposal_id          uuid NOT NULL REFERENCES ingest_proposals,
    position             integer NOT NULL,
    key                  text NOT NULL,
    kind                 text NOT NULL,
    statement            text NOT NULL,
    scope                text NOT NULL,
    -- As asserted, and by whom. Never `verified`, `disputed` or `contradicted`.
    asserted_status      text NOT NULL CHECK (asserted_status IN ('supported', 'inferred', 'unknown')),
    asserted_by          text NOT NULL,
    confidence           text NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
    confidence_rationale text NOT NULL,
    lifecycle            text NOT NULL DEFAULT 'current' CHECK (lifecycle = 'current'),
    UNIQUE (proposal_id, key)
);
CREATE INDEX ingest_claims_of_run ON ingest_claims (run_id);

-- One location of one snapshot, shared by every claim that cites it. Which bytes it is
-- of is said in full: the run, the path, the version, and the content's identity.
CREATE TABLE ingest_evidence (
    evidence_id uuid PRIMARY KEY,
    run_id      uuid NOT NULL REFERENCES ingestion_runs,
    type        text NOT NULL CHECK (type = 'file'),
    path        text NOT NULL,
    version     text NOT NULL CHECK (version IN ('commit', 'working')),
    -- Both null for the whole file.
    first_line  integer,
    last_line   integer,
    content     text NOT NULL,
    UNIQUE NULLS NOT DISTINCT (run_id, path, version, first_line, last_line, content),
    CHECK ((first_line IS NULL) = (last_line IS NULL))
);

CREATE TABLE ingest_support (
    claim_id     uuid NOT NULL REFERENCES ingest_claims,
    evidence_id  uuid NOT NULL REFERENCES ingest_evidence,
    relationship text NOT NULL CHECK (relationship IN ('supports', 'contradicts', 'context')),
    rationale    text NOT NULL,
    -- When Relay read the location for this claim.
    checked_at   timestamptz NOT NULL,
    PRIMARY KEY (claim_id, evidence_id, relationship)
);

-- `supersedes` is only ever proposed here: its target stays current.
CREATE TABLE ingest_claim_relations (
    source_claim uuid NOT NULL REFERENCES ingest_claims,
    target_claim uuid NOT NULL REFERENCES ingest_claims,
    type         text NOT NULL CHECK (type IN (
        'depends_on', 'contradicts', 'refines', 'affects', 'supersedes')),
    PRIMARY KEY (source_claim, target_claim, type),
    CHECK (source_claim <> target_claim)
);

CREATE TABLE ingest_claim_refusals (
    proposal_id uuid NOT NULL REFERENCES ingest_proposals,
    key         text NOT NULL,
    position    integer NOT NULL,
    -- Which check refused it, and why.
    failed      text NOT NULL,
    reason      text NOT NULL,
    PRIMARY KEY (proposal_id, key)
);
