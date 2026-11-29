-- The counterpart's review of a round, and the Analyst's response to its reply, are work
-- like any other: owed, claimed by a worker of the role, and called for (slice 4 step 3).
ALTER TABLE assignments DROP CONSTRAINT assignments_kind_check;
ALTER TABLE assignments ADD CONSTRAINT assignments_kind_check CHECK (kind IN
    ('build', 'remediate', 'review', 'integrate', 'reconfirm', 'correct', 'complete',
     'revise', 'plan', 'specify', 'seal', 'assess', 'red', 'counterpart', 'respond'));

-- The work the counterpart owes in a round. One at a time.
ALTER TABLE exchange_rounds ADD COLUMN review_by uuid REFERENCES assignments;

-- A host that has a pass and cannot prepare the call for this exchange's frozen profile
-- (its agent definition is gone, say) is not a counterpart for it, until it next prepares
-- such a call (S4-3.7).
CREATE TABLE counterpart_unable (
    exchange_id uuid NOT NULL REFERENCES exchanges,
    host        text NOT NULL,
    reason      text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (exchange_id, host)
);
