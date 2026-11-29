-- An exchange whose feature was cancelled is retired with it: nothing of it is owed, and
-- a reply that arrives afterwards is evidence and nothing more (S4-S2-1.1).
ALTER TABLE exchanges DROP CONSTRAINT exchanges_state_check;
ALTER TABLE exchanges ADD CONSTRAINT exchanges_state_check CHECK (state IN
    ('open', 'waiting', 'gated', 'closed', 'sent_back', 'superseded', 'retired'));

-- A request the counterpart asks again after seeing its answer keeps what it was
-- answered before, and when the counterpart saw it (S4-S2-1.8).
ALTER TABLE exchange_requests ADD COLUMN history jsonb NOT NULL DEFAULT '[]'::jsonb;
