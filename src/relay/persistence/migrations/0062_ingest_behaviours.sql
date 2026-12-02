-- Relay Ingest, slice I-4: behaviours. Something the system does that can be seen from
-- outside it, in parts: what comes in, what must hold, what comes out, how it fails.
-- Each part rests on claims. How a part is known is derived from those claims when it
-- is read, and is stored nowhere.
CREATE TABLE ingest_behaviours (
    behaviour_id uuid PRIMARY KEY,
    run_id       uuid NOT NULL REFERENCES ingestion_runs,
    proposal_id  uuid NOT NULL REFERENCES ingest_proposals,
    position     integer NOT NULL,
    key          text NOT NULL,
    capability   text NOT NULL,
    -- A path of the checkout, as declared.
    component    text NOT NULL,
    UNIQUE (proposal_id, key)
);
CREATE INDEX ingest_behaviours_of_run ON ingest_behaviours (run_id);

-- A part of a behaviour, in the order it was written. Two parts worded alike are two.
CREATE TABLE ingest_behaviour_parts (
    behaviour_id uuid NOT NULL REFERENCES ingest_behaviours,
    kind         text NOT NULL CHECK (kind IN (
        'stimulus', 'precondition', 'outcome', 'failure_mode')),
    position     integer NOT NULL,
    text         text NOT NULL,
    PRIMARY KEY (behaviour_id, kind, position)
);

-- Which claims a part rests on. Nothing links a claim to a behaviour as a whole.
CREATE TABLE ingest_behaviour_part_claims (
    behaviour_id uuid NOT NULL,
    kind         text NOT NULL,
    position     integer NOT NULL,
    claim_id     uuid NOT NULL REFERENCES ingest_claims,
    PRIMARY KEY (behaviour_id, kind, position, claim_id),
    FOREIGN KEY (behaviour_id, kind, position) REFERENCES ingest_behaviour_parts
);

CREATE TABLE ingest_behaviour_refusals (
    proposal_id uuid NOT NULL REFERENCES ingest_proposals,
    key         text NOT NULL,
    position    integer NOT NULL,
    component   text,
    failed      text NOT NULL,
    reason      text NOT NULL,
    PRIMARY KEY (proposal_id, key)
);

-- An ingestion call is of a stage, and its reply was asked under a schema: a reply is
-- applied by what it was recorded with, whatever a later command was asked for. A call
-- made before this is an architecture call under the first schema.
ALTER TABLE ingest_calls DROP CONSTRAINT ingest_calls_stage_check;
ALTER TABLE ingest_calls ADD CONSTRAINT ingest_calls_stage_check
    CHECK (stage IN ('architecture', 'behaviour'));
ALTER TABLE ingest_calls ADD COLUMN reply_schema text NOT NULL DEFAULT 'architecture/1';
