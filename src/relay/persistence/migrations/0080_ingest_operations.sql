-- Ingest, slice I-10 (C-1, C-3, C-5, C-7, C-9). Work Relay is asked to do of a run has a
-- durable identity for its whole life: an operation, by its run, kind and key. A
-- discovery's key is its stage and normalised selection. Each attempt is a call; the
-- operation says which is current, and keeps the earlier ones.
CREATE TABLE ingest_operations (
    operation_id  uuid PRIMARY KEY,
    run_id        uuid NOT NULL REFERENCES ingestion_runs,
    project_id    text NOT NULL REFERENCES projects,
    kind          text NOT NULL CHECK (kind IN ('discovery')),
    key           text NOT NULL,
    -- requested: asked for, and refused before anything was admitted (budget, say).
    -- bound: an attempt is under way, or returned and not yet applied. done: applied.
    -- owed: its last attempt gave nothing usable. kept: its last attempt's reply was
    -- kept without effect, and only an explicit retry makes another. superseded: a
    -- refresh carried the run past it. abandoned: its run was abandoned.
    state         text NOT NULL CHECK (state IN (
        'requested', 'owed', 'bound', 'done', 'kept', 'superseded', 'abandoned')),
    attempt       uuid REFERENCES ingest_calls,
    attempts      jsonb NOT NULL DEFAULT '[]',
    why           text,
    superseded_by uuid REFERENCES ingestion_runs,
    made_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, kind, key)
);

-- A call: its operation; the request that asked for it, so that the same request sent
-- again is the same call; whether the lease rule judges its authority (not for a call
-- recorded before it existed); and the Product Owner's release of a call whose
-- provider's end could not be observed.
ALTER TABLE ingest_calls ADD COLUMN operation_id uuid REFERENCES ingest_operations;
ALTER TABLE ingest_calls ADD COLUMN request_id text;
CREATE UNIQUE INDEX one_ingest_call_a_request ON ingest_calls (project_id, request_id)
    WHERE request_id IS NOT NULL;
ALTER TABLE ingest_calls ADD COLUMN lease_rule boolean NOT NULL DEFAULT true;
UPDATE ingest_calls SET lease_rule = false;
ALTER TABLE ingest_calls ADD COLUMN released_at timestamptz;
ALTER TABLE ingest_calls ADD COLUMN released_by text;
ALTER TABLE ingest_calls ADD COLUMN release jsonb;
ALTER TABLE ingest_calls DROP CONSTRAINT ingest_calls_state_check;
ALTER TABLE ingest_calls ADD CONSTRAINT ingest_calls_state_check CHECK (state IN (
    'intended', 'returned', 'applied', 'unusable', 'gave_nothing', 'not_started',
    'uncertain', 'kept'));

-- What a caller wrote of its reply after it had lost the call: kept, with the token it
-- was given, once however often it is written, and of no effect.
CREATE TABLE ingest_call_late_results (
    call_id     uuid NOT NULL REFERENCES ingest_calls,
    token       uuid NOT NULL,
    digest      text NOT NULL,
    reply       jsonb,
    written_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (call_id, token, digest)
);

-- A call's owner token as issued, kept when the call's ownership is cleared: what a
-- late result is matched against.
ALTER TABLE ingest_calls ADD COLUMN issued_token uuid;
UPDATE ingest_calls SET issued_token = owner;

-- A run abandoned: the one terminal end of a run that never had an accepted theory.
ALTER TABLE ingestion_runs ADD COLUMN abandoned_at timestamptz;
ALTER TABLE ingestion_runs ADD COLUMN abandoned_by text;

-- The upgrade (C-7): every discovery call recorded before operations existed is an
-- attempt of the operation its stage and selection name. A call not yet ended, or
-- returned, is that operation's current attempt; one applied, its last.
INSERT INTO ingest_operations (operation_id, run_id, project_id, kind, key, state, attempt, attempts)
SELECT gen_random_uuid(), c.run_id, c.project_id, 'discovery',
       c.stage || ':' || CASE WHEN jsonb_array_length(c.scopes) = 0 THEN '.'
                              ELSE (SELECT string_agg(s, ',' ORDER BY s) FROM jsonb_array_elements_text(c.scopes) s) END,
       'owed', NULL, '[]'
FROM ingest_calls c WHERE c.stage IN ('architecture', 'behaviour')
ON CONFLICT (run_id, kind, key) DO NOTHING;
UPDATE ingest_calls c SET operation_id = o.operation_id FROM ingest_operations o
WHERE c.stage IN ('architecture', 'behaviour') AND o.run_id = c.run_id AND o.kind = 'discovery'
  AND o.key = c.stage || ':' || CASE WHEN jsonb_array_length(c.scopes) = 0 THEN '.'
                                     ELSE (SELECT string_agg(s, ',' ORDER BY s) FROM jsonb_array_elements_text(c.scopes) s) END;
UPDATE ingest_operations o SET
    attempts = (SELECT jsonb_agg(c.call_id ORDER BY c.started_at) FROM ingest_calls c WHERE c.operation_id = o.operation_id),
    attempt = (SELECT c.call_id FROM ingest_calls c WHERE c.operation_id = o.operation_id ORDER BY c.started_at DESC LIMIT 1);
UPDATE ingest_operations o SET state = CASE c.state
        WHEN 'applied' THEN 'done'
        WHEN 'intended' THEN 'bound'
        WHEN 'returned' THEN 'bound'
        ELSE 'owed' END
FROM ingest_calls c WHERE c.call_id = o.attempt;
