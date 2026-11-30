-- A best-effort review whose call the Product Owner set aside buys no further round, and
-- keeps the cap it started with: the decision is its own fact (S4-S3B-3.3).
ALTER TABLE exchanges ADD COLUMN no_more_rounds boolean NOT NULL DEFAULT false;
-- What a worker said it lacked, when it lacked a pass: the boundary of its exact runtime.
-- Only a pass of that boundary repairs it (S4-S3B-3.5).
ALTER TABLE counterpart_unable ADD COLUMN digest text;
-- 0034 read any reason that mentioned an allowance as the allowance used. Only the
-- control plane's own words for that say so; a missing worker's reason that happens to
-- mention one is a wait for a counterpart (S4-S3B-3.11).
UPDATE exchanges e SET waiting_for = 'counterpart'
 WHERE e.state = 'waiting' AND e.waiting_for = 'allowance'
   AND NOT EXISTS (
       SELECT 1 FROM events v
        WHERE v.project_id = e.project_id AND v.event_type = 'exchange.counterpart_unavailable'
          AND v.subject_id = e.exchange_id::text
          AND v.payload->>'why' LIKE 'the review''s allowance of % call(s) is used'
          AND v.sequence = (SELECT max(w.sequence) FROM events w WHERE w.project_id = v.project_id
                             AND w.event_type = 'exchange.counterpart_unavailable'
                             AND w.subject_id = v.subject_id));
