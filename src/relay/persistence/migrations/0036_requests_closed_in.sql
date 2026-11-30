-- The round whose reply closed a request: shown at the gate with what it asked and was
-- answered (S4-S4-1.4). Null for one closed before this was kept.
ALTER TABLE exchange_requests ADD COLUMN closed_in uuid REFERENCES exchange_rounds;
