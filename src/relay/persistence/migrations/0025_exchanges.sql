-- A counterpart's review of a roadmap proposal (slice 4; the build contract is
-- docs/consensus/slice-4/round-4-claude-build-contract.md).
--
-- One exchange follows one proposal from the work that asked for it (its commission) to
-- the decision of its gate, through every amendment and every change of basis. It keeps
-- what it started with: the policy, the cap on rounds, the allowance of calls, the
-- provider and the model asked for.
CREATE TABLE exchanges (
    exchange_id   uuid PRIMARY KEY,
    project_id    text NOT NULL,
    feature_id    text NOT NULL,
    -- The Analyst's work the proposal answers: plan, revise or correct.
    commission    uuid REFERENCES assignments,
    -- The exchange whose outstanding findings this one carries on.
    inherits_from uuid REFERENCES exchanges,
    policy        text NOT NULL CHECK (policy IN ('required', 'best_effort', 'disabled')),
    provider      text NOT NULL,
    model         text NOT NULL,
    cap           integer NOT NULL CHECK (cap >= 0),
    allowance     integer NOT NULL CHECK (allowance >= 0),
    used          integer NOT NULL DEFAULT 0 CHECK (used >= 0 AND used <= allowance),
    -- open: rounds are going on. waiting: a required counterpart cannot be had. gated:
    -- its gate is open. closed: its gate was approved. sent_back: its gate was sent back.
    -- superseded: another commission's proposal took its place.
    state         text NOT NULL DEFAULT 'open' CHECK (state IN
        ('open', 'waiting', 'gated', 'closed', 'sent_back', 'superseded')),
    -- How its gate opened: agreed, not_agreed or not_reviewed.
    outcome       text CHECK (outcome IN ('agreed', 'not_agreed', 'not_reviewed')),
    gate_id       uuid REFERENCES gates,
    -- The material the gate was opened on: what an approval is held to.
    gate_material text,
    started_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (project_id, feature_id) REFERENCES features
);

CREATE TABLE exchange_rounds (
    round_id         uuid PRIMARY KEY,
    exchange_id      uuid NOT NULL REFERENCES exchanges,
    -- Round nought is not a round of the counterpart's: what was carried on from an
    -- earlier exchange hangs from it, and it is never owed.
    number           integer NOT NULL CHECK (number >= 0),
    roadmap_revision integer NOT NULL,
    -- What the counterpart is shown: the gate's manifest as it would be, stored once.
    material         jsonb NOT NULL,
    digest           text NOT NULL,
    -- owed: the counterpart owes a reply. replied: the Analyst owes a response.
    -- responded: the Analyst answered. abandoned: overtaken by new material.
    -- settled: nothing more is owed in it.
    state            text NOT NULL DEFAULT 'owed' CHECK (state IN
        ('owed', 'replied', 'responded', 'abandoned', 'settled')),
    reply            jsonb,
    disposition      text CHECK (disposition IN
        ('ACCEPT', 'ACCEPT_WITH_RESERVATIONS', 'CHALLENGE', 'REQUEST_INFORMATION')),
    -- A reply that arrived for a round no longer owed: kept, and applied to nothing.
    late_reply       jsonb,
    response         jsonb,
    -- The Analyst's work that owes the response, once step 3 owes it as work.
    response_by      uuid REFERENCES assignments,
    issued_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (exchange_id, number)
);

CREATE TABLE exchange_findings (
    finding_id   uuid PRIMARY KEY,
    exchange_id  uuid NOT NULL REFERENCES exchanges,
    raised_in    uuid NOT NULL REFERENCES exchange_rounds,
    -- Where it was first raised, when it was carried from an earlier exchange.
    inherited_of uuid REFERENCES exchange_findings,
    claim        text NOT NULL,
    evidence     text NOT NULL,
    resolution   text NOT NULL,
    blocking     boolean NOT NULL,
    -- outstanding: blocks agreement. resolved: the counterpart said so. disposed: the
    -- Product Owner decided past it. superseded: its exchange was replaced, and it was
    -- carried on. reservation: not blocking, and shown.
    state        text NOT NULL CHECK (state IN
        ('outstanding', 'resolved', 'disposed', 'superseded', 'reservation')),
    resolved_in  uuid REFERENCES exchange_rounds,
    -- The Analyst's answer: accepted or rebutted, and why.
    answer       jsonb
);

CREATE TABLE exchange_requests (
    request_id   uuid PRIMARY KEY,
    exchange_id  uuid NOT NULL REFERENCES exchanges,
    raised_in    uuid NOT NULL REFERENCES exchange_rounds,
    inherited_of uuid REFERENCES exchange_requests,
    asked        text NOT NULL,
    state        text NOT NULL CHECK (state IN
        ('unanswered', 'answered', 'closed', 'disposed', 'superseded')),
    answer       text,
    answered_in  uuid REFERENCES exchange_rounds
);

-- A call of the counterpart's, holding a slot of its exchange's allowance from its
-- admission. Given back once, if it is found never to have been launched.
CREATE TABLE exchange_slots (
    invocation_id uuid PRIMARY KEY,
    exchange_id   uuid NOT NULL REFERENCES exchanges,
    reserved_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    released_at   timestamptz
);
