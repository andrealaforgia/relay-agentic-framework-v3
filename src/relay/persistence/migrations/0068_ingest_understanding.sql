-- Ingest, slice I-7, step 4: what the Interpreter is given of the accepted theory, and
-- the record of it.

-- Each time theory was supplied to a conversation: which version, which components were
-- named, the files whose disclosure the words given rested on, and the approval it was
-- given under. What may be given again is decided from this (I-7-R2.6, I-7-R3.7).
CREATE TABLE conversation_theory_supplies (
    supply_id         uuid PRIMARY KEY,
    conversation_id   uuid NOT NULL REFERENCES conversations,
    turn_id           uuid REFERENCES conversation_turns,
    project_id        text NOT NULL REFERENCES projects,
    theory_id         uuid NOT NULL REFERENCES ingest_theories,
    version           integer NOT NULL,
    components        jsonb NOT NULL,
    -- [[path, version]]: every file a text that was given may have drawn on.
    files             jsonb NOT NULL,
    approval_revision integer NOT NULL,
    supplied_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX conversation_theory_supplies_of ON conversation_theory_supplies (conversation_id);

-- A turn reads one version: the one accepted at its first read (I-7-R2.7).
ALTER TABLE conversation_turns ADD COLUMN theory_id uuid REFERENCES ingest_theories;

-- What a text the Interpreter wrote drew on: everything its conversation had been
-- supplied by then. A feature started from an analysis keeps that with its problem.
ALTER TABLE analyses ADD COLUMN drew_on jsonb;
ALTER TABLE notes ADD COLUMN drew_on jsonb;
ALTER TABLE features ADD COLUMN drew_on jsonb;
