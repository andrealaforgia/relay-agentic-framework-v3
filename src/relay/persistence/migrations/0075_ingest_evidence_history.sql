-- Ingest, slice I-8 as built, review 2 (I-8-B2.9). Evidence kept as history of an
-- earlier snapshot and evidence checked now are different things, even of the same
-- bytes at the same lines: only current evidence is shared between the claims citing it.
DO $$
DECLARE
    found text;
BEGIN
    SELECT conname INTO found FROM pg_constraint
    WHERE conrelid = 'ingest_evidence'::regclass AND contype = 'u';
    EXECUTE format('ALTER TABLE ingest_evidence DROP CONSTRAINT %I', found);
END
$$;
CREATE UNIQUE INDEX ingest_evidence_current
    ON ingest_evidence (run_id, path, version, first_line, last_line, content) NULLS NOT DISTINCT
    WHERE stale IS NULL;
