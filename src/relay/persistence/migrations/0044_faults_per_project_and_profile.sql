-- A fault is seen, and cleared, on the ledger of each project it was seen in: the same
-- worker meeting the same boundary in two projects has two observations, each opened
-- and closed on its own project's ledger, with its own feature (S5-S2B-2.8). With each,
-- the model and effort of the call it was seen for, so that a later check works out the
-- runtime as admission would, through the worker's own discovery and the policy stated
-- now (S5-S2B-2.1, S5-S2B-2.2).
ALTER TABLE worker_faults ADD COLUMN model text;
ALTER TABLE worker_faults ADD COLUMN effort text;
ALTER TABLE worker_faults DROP CONSTRAINT worker_faults_pkey;
ALTER TABLE worker_faults ADD PRIMARY KEY (worker_id, boundary, project_id);
