-- Ingest, slice I-8, step 4: a turn reads one observation of the trunk, as it reads one
-- version of the theory; and each supply records the observation it was made against.
ALTER TABLE conversation_turns ADD COLUMN observed jsonb;
ALTER TABLE conversation_theory_supplies ADD COLUMN observed jsonb;
