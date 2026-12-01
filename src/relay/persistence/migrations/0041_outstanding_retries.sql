-- A person's retry the build before kept only on the call's own record, which a late
-- result of that call then cleared: if no call has been admitted since, the retry is
-- still to be made, and the event the decision wrote names it (S5-S2A-3.5). Restored,
-- so that the call admitted next is marked as the retry's one call.
UPDATE invocations p SET retry_authorised_by = e.payload ->> 'by'
    FROM events e
    WHERE e.event_type = 'invocation.retry_authorised'
    AND e.payload ->> 'invocation_id' = p.invocation_id::text
    AND p.retry_authorised_by IS NULL
    AND NOT EXISTS (
        SELECT 1 FROM invocations s WHERE s.assignment_id = p.assignment_id
        AND s.attempt > p.attempt);
