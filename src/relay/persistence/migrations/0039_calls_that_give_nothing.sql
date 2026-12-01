-- Slice 5, step 2a. A call the provider refused for its rate limit or its load is
-- throttled: nothing was got, and it is not one of the calls after which a person is
-- asked. Calls that give nothing in a row are counted on their own, and the work waits
-- between them, on the database's clock.
ALTER TABLE invocations DROP CONSTRAINT invocations_state_check;
ALTER TABLE invocations ADD CONSTRAINT invocations_state_check
    CHECK (state IN ('intended', 'returned', 'errored', 'applied', 'rejected', 'overtaken',
                     'not_started', 'uncertain', 'throttled'));

-- Not to be taken up before this, and why: not claimed, not admitted, not announced and
-- not published until then.
ALTER TABLE assignments ADD COLUMN not_before timestamptz;
ALTER TABLE assignments ADD COLUMN waiting_because text;

-- The call a person's retry authorised this one in place of: what it gives is held to
-- that one call, through its application (S5-3.3).
ALTER TABLE invocations ADD COLUMN retry_of uuid REFERENCES invocations (invocation_id);
-- A retry admitted by an earlier build, before this column: the call admitted next after
-- one a person authorised a retry of is that retry (S5-S2A-1.4).
UPDATE invocations s SET retry_of = p.invocation_id FROM invocations p
    WHERE p.assignment_id = s.assignment_id AND s.attempt = p.attempt + 1
    AND p.retry_authorised_by IS NOT NULL AND s.retry_of IS NULL;

-- What the provider said of its limits during the call, as it said it: kept with the
-- call whatever its end, and read for when a window it was refused for resets
-- (S5-S2A-1.5).
ALTER TABLE invocations ADD COLUMN limits jsonb;
