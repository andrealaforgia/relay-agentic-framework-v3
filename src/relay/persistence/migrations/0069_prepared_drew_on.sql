-- Ingest, slice I-7: what an action the Interpreter prepared was written from. Its words
-- are given again only while what its conversation had been supplied may be (I-7-B2.1).
ALTER TABLE prepared_actions ADD COLUMN drew_on jsonb;
