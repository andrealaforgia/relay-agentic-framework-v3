-- A feature cancelled before cancellation retired its exchanges (0026) left them as they
-- were: an owed round could still be answered and open a gate on a cancelled feature
-- (S4-S2-2.5). They are retired now, as cancellation retires them from here on.
UPDATE exchange_rounds r SET state = 'abandoned'
  FROM exchanges e JOIN features f USING (project_id, feature_id)
 WHERE r.exchange_id = e.exchange_id AND f.closed_by = 'cancelled'
   AND e.state IN ('open', 'waiting', 'gated', 'sent_back')
   AND r.state IN ('owed', 'replied');
UPDATE exchanges e SET state = 'retired'
  FROM features f
 WHERE f.project_id = e.project_id AND f.feature_id = e.feature_id
   AND f.closed_by = 'cancelled' AND e.state IN ('open', 'waiting', 'gated', 'sent_back');

-- The digest of the reviewed material a Product Owner's approval was of, kept with its
-- receipt, so that the same request sent again is answered with it (S4-S2-2.9).
ALTER TABLE human_actions ADD COLUMN material text;
