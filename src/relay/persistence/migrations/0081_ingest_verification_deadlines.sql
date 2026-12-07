-- Ingest, slice I-10 (C-6). A verification's reservation has a deadline before it is
-- admitted, and its owner a lease after: database instants, by which recovery may
-- conclude what an owner it cannot see left. Executions recorded before these existed
-- have neither, and are recovered as they were.
ALTER TABLE ingest_verifications ADD COLUMN reserved_until timestamptz;
ALTER TABLE ingest_verifications ADD COLUMN lease_until timestamptz;
