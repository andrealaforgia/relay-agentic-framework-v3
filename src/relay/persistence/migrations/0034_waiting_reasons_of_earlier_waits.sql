-- A review already waiting when 0033 came had no reason on record. The reason the control
-- plane gave is in the ledger: the allowance used, a call set aside, or else no
-- counterpart to be had. Read from there, so a wait for want of a counterpart can be ended
-- by one that appears, and the others stay the Product Owner's (S4-S3B-2.6).
UPDATE exchanges e SET
    waiting_for = CASE
        WHEN said.why LIKE '%allowance%' THEN 'allowance'
        WHEN said.why LIKE '%set the counterpart''s call aside%' THEN 'set_aside'
        ELSE 'counterpart' END,
    waiting_since = coalesce(said.recorded_at, e.started_at)
FROM exchanges x LEFT JOIN LATERAL (
    SELECT v.payload->>'why' AS why, v.recorded_at FROM events v
     WHERE v.project_id = x.project_id AND v.event_type = 'exchange.counterpart_unavailable'
       AND v.subject_id = x.exchange_id::text
     ORDER BY v.sequence DESC LIMIT 1) said ON true
WHERE e.exchange_id = x.exchange_id AND e.state = 'waiting' AND e.waiting_for IS NULL;
