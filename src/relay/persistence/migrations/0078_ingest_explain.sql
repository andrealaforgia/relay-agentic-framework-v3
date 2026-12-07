-- Ingest, slice I-9 (C-5, C-7). A conversation may be bound, when it is opened: to a
-- theory version and the components it may read (an explanation), or to a behaviour
-- of a version that the Product Owner selected (a behaviour session).
CREATE TABLE conversation_bindings (
    conversation_id uuid PRIMARY KEY REFERENCES conversations,
    project_id      text NOT NULL REFERENCES projects,
    kind            text NOT NULL CHECK (kind IN ('explain', 'behaviour')),
    theory_id       uuid NOT NULL REFERENCES ingest_theories,
    version         integer NOT NULL,
    -- The components an explanation may read; empty for every component.
    components      jsonb NOT NULL DEFAULT '[]',
    -- A behaviour session's subject: the project, the version and the behaviour.
    subject         jsonb,
    made_at         timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- What Relay included in each response it built in a conversation's turn: the full
-- identities of the claims whose complete records were in it. Written in the
-- transaction that built the response; nothing claims it was delivered.
CREATE TABLE conversation_inclusions (
    inclusion_id    uuid PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES conversations,
    turn_id         uuid,
    what            text NOT NULL CHECK (what IN ('briefing', 'page')),
    claims          jsonb NOT NULL,
    made_at         timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX conversation_inclusions_of ON conversation_inclusions (conversation_id);

-- A tool a bound conversation may not use, asked for all the same: refused at dispatch,
-- and counted.
CREATE TABLE conversation_tool_refusals (
    conversation_id uuid NOT NULL REFERENCES conversations,
    tool            text NOT NULL,
    refused_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- An explanation: the question, as typed; the checked, masked answer; the version and
-- scope; and its turn, whose account is the call's. Never a claim, never evidence.
CREATE TABLE ingest_explanations (
    explanation_id  uuid PRIMARY KEY,
    project_id      text NOT NULL REFERENCES projects,
    conversation_id uuid NOT NULL REFERENCES conversations,
    turn_id         uuid,
    theory_id       uuid NOT NULL REFERENCES ingest_theories,
    version         integer NOT NULL,
    components      jsonb NOT NULL,
    question        text NOT NULL,
    state           text NOT NULL CHECK (state IN ('checked', 'unchecked', 'did not end')),
    result          jsonb NOT NULL,
    made_at         timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- An analysis and a feature keep the behaviour a session was opened for, and the
-- versions that were supplied (I-9, C-7).
ALTER TABLE analyses ADD COLUMN subject jsonb;
ALTER TABLE features ADD COLUMN origin jsonb;
