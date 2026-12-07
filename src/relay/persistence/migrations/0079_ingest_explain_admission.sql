-- Ingest, slice I-9 (I-9-B2.3, I-9-B2.5). An explanation's conversation is bound to the
-- revision of the approval for Claude its briefing was prepared under: its turn is
-- admitted only while that revision is the one in force. An explanation is recorded as
-- asked before its call is made, and settled on the same row: one whose call is lost
-- stays on record, as asked.
ALTER TABLE conversation_bindings ADD COLUMN approval_revision integer;
ALTER TABLE ingest_explanations DROP CONSTRAINT ingest_explanations_state_check;
ALTER TABLE ingest_explanations ADD CONSTRAINT ingest_explanations_state_check
    CHECK (state IN ('asked', 'checked', 'unchecked', 'did not end'));
