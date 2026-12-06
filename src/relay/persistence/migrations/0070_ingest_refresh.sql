-- Ingest, slice I-8, step 1: a refresh run, and what it carried from its baseline.

-- A refresh is a run that names the theory version it refreshes, pinned with that
-- version's input identity, and is not read as whole until its carry has committed.
ALTER TABLE ingestion_runs ADD COLUMN refreshes uuid REFERENCES ingest_theories;
ALTER TABLE ingestion_runs ADD COLUMN refreshes_identity text;
ALTER TABLE ingestion_runs ADD COLUMN refresh_state text
    CHECK (refresh_state IN ('pinned', 'carried'));
-- What changed, what is stale and why, and what is to be reanalysed: as computed when
-- it was carried.
ALTER TABLE ingestion_runs ADD COLUMN refresh jsonb;
ALTER TABLE ingestion_runs ADD CONSTRAINT refresh_is_whole
    CHECK ((refreshes IS NULL) = (refresh_state IS NULL)
       AND (refreshes IS NULL) = (refreshes_identity IS NULL));

-- A claim may be stale; a carried one keeps its lineage, the call or person it came
-- from, and the impact still outstanding on it.
ALTER TABLE ingest_claims DROP CONSTRAINT ingest_claims_lifecycle_check;
ALTER TABLE ingest_claims ADD CONSTRAINT ingest_claims_lifecycle_check
    CHECK (lifecycle IN ('current', 'stale'));
ALTER TABLE ingest_claims ADD COLUMN carried_from uuid REFERENCES ingest_claims;
ALTER TABLE ingest_claims ADD COLUMN origin_call uuid;
ALTER TABLE ingest_claims ADD COLUMN impact jsonb;

-- A stale citation is history: of the snapshot where its bytes were last checked.
ALTER TABLE ingest_evidence ADD COLUMN stale text;
ALTER TABLE ingest_evidence ADD COLUMN of_run uuid REFERENCES ingestion_runs;
ALTER TABLE ingest_evidence ADD CONSTRAINT stale_is_of_a_run
    CHECK ((stale IS NULL) = (of_run IS NULL));

ALTER TABLE ingest_behaviours ADD COLUMN carried_from uuid REFERENCES ingest_behaviours;
ALTER TABLE ingest_behaviours ADD COLUMN origin_call uuid;
ALTER TABLE ingest_questions ADD COLUMN carried_from uuid REFERENCES ingest_questions;
-- Reopened by a refresh: open again, whatever decision it had, which is kept.
ALTER TABLE ingest_questions ADD COLUMN reopened jsonb;
ALTER TABLE ingest_decisions ADD COLUMN carried_from uuid REFERENCES ingest_decisions;
ALTER TABLE ingest_verify_proposals ADD COLUMN carried_from uuid REFERENCES ingest_verify_proposals;
ALTER TABLE ingest_verify_proposals ADD COLUMN no_longer text;

ALTER TABLE ingest_claim_revisions DROP CONSTRAINT ingest_claim_revisions_cause_check;
ALTER TABLE ingest_claim_revisions ADD CONSTRAINT ingest_claim_revisions_cause_check
    CHECK (cause IN ('proposal', 'forget', 'rendering', 'decision', 'review', 'refresh'));

ALTER TABLE ingest_theories DROP CONSTRAINT ingest_theories_state_check;
ALTER TABLE ingest_theories ADD CONSTRAINT ingest_theories_state_check
    CHECK (state IN ('accepted', 'failed', 'superseded', 'not_of_the_trunk',
                     'trunk_not_established', 'baseline_displaced',
                     'not_from_the_accepted_version'));
