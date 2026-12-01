-- 0039 was opened by a build under review, so what follows it is here and not there
-- (S5-S2A-2.4).

-- A retry admitted by an earlier build, before `retry_of` was kept: the first call after
-- one a person authorised a retry of, by its own record or by the event the decision
-- wrote, which a late result cannot clear, and passing over calls whose worker was
-- stopped before launching them, which spent nothing (S5-S2A-1.4, S5-S2A-2.3).
UPDATE invocations s SET retry_of = p.invocation_id
    FROM invocations p
    WHERE p.assignment_id = s.assignment_id AND s.attempt > p.attempt AND s.retry_of IS NULL
    AND (p.retry_authorised_by IS NOT NULL OR EXISTS (
        SELECT 1 FROM events e WHERE e.event_type = 'invocation.retry_authorised'
        AND e.payload ->> 'invocation_id' = p.invocation_id::text))
    AND NOT EXISTS (
        SELECT 1 FROM invocations m WHERE m.assignment_id = s.assignment_id
        AND m.attempt > p.attempt AND m.attempt < s.attempt
        AND NOT (m.state = 'not_started' AND (m.reason LIKE 'the worker was told to stop%'
                                             OR m.reason LIKE 'cut short before the call began%')));

-- What the provider said of its limits during the call, as it said it: kept with the
-- call whatever its end, and read for when a window it was refused for resets
-- (S5-S2A-1.5).
ALTER TABLE invocations ADD COLUMN limits jsonb;
