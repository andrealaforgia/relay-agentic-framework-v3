-- A feature cancelled before cancelling retired its policy may still have one in force.
-- It is off from here, for the reason it would have been given (S6-S3-2.2).
UPDATE autonomy_policies p
   SET state = 'off', ended_at = clock_timestamp(), ended_because = 'the feature was cancelled'
  FROM features f
 WHERE f.project_id = p.project_id AND f.feature_id = p.feature_id
   AND f.closed_by = 'cancelled' AND p.state = 'on';
