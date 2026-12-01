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
