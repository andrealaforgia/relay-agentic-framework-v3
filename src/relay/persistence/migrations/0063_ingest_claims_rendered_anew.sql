-- Relay Ingest, slice I-4 (I-4-B2.1): a claims revision made because Relay now renders
-- what is recorded otherwise than it did. Nothing of the claims changed; the earlier
-- revision keeps its digest, so a file written under it is still known for Relay's.
ALTER TABLE ingest_claim_revisions DROP CONSTRAINT ingest_claim_revisions_cause_check;
ALTER TABLE ingest_claim_revisions ADD CONSTRAINT ingest_claim_revisions_cause_check
    CHECK (cause IN ('proposal', 'forget', 'rendering'));
