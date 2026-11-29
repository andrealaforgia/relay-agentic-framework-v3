-- A gate opened on a cancelled feature, by a reply that arrived before cancellation
-- retired exchanges (0026) and before the repair of them (0027), is closed: nothing of a
-- cancelled feature is put to the Product Owner (S4-S2-3.5).
UPDATE inbox_items i SET state = 'closed'
  FROM gates g JOIN features f USING (project_id, feature_id)
 WHERE i.gate_id = g.gate_id AND g.state = 'open' AND f.closed_by = 'cancelled';
UPDATE gates g SET state = 'superseded', outcome = 'superseded'
  FROM features f
 WHERE f.project_id = g.project_id AND f.feature_id = g.feature_id
   AND g.state = 'open' AND f.closed_by = 'cancelled';
