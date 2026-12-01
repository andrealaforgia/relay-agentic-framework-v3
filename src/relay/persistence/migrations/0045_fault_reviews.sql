-- The review a counterpart's fault was seen for, so that the command it suggests is
-- bound to that review and refused once another review of the feature has replaced it
-- (S5-S2B-3.8).
ALTER TABLE worker_faults ADD COLUMN exchange_id text;
