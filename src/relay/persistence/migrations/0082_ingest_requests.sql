-- Ingest, slice I-10 as built, round one (I-10-B1.2, B1.3, B1.4).
--
-- A discovery's selection, kept as the list it is: its key is for identity, and a path
-- may hold a comma. For an operation made before this, the selection its latest call
-- was given, or else its key read as it was written.
ALTER TABLE ingest_operations ADD COLUMN selection jsonb;
UPDATE ingest_operations o SET selection = coalesce(
    (SELECT c.scopes FROM ingest_calls c WHERE c.call_id = o.attempt),
    CASE WHEN substr(o.key, strpos(o.key, ':') + 1) = '.' THEN '[]'::jsonb
         ELSE to_jsonb(string_to_array(substr(o.key, strpos(o.key, ':') + 1), ',')) END);
ALTER TABLE ingest_operations ALTER COLUMN selection SET NOT NULL;

-- A request: what the operator authorised, bound from its first durable moment (a
-- refusal included), and what it made. The same request sent again is held to what
-- it asked; one that asks for something else is refused. `asked` is NULL for a request
-- recorded before this, which is held to the call it made.
CREATE TABLE ingest_requests (
    project_id   text NOT NULL REFERENCES projects,
    request_id   text NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('discovery', 'review', 'verification')),
    run_id       uuid REFERENCES ingestion_runs,
    asked        jsonb,
    operation_id uuid REFERENCES ingest_operations,
    made         jsonb,
    made_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (project_id, request_id)
);
INSERT INTO ingest_requests (project_id, request_id, kind, run_id, operation_id, made)
SELECT project_id, request_id, 'discovery', run_id, operation_id,
       jsonb_build_object('call', call_id::text)
FROM ingest_calls WHERE request_id IS NOT NULL;
