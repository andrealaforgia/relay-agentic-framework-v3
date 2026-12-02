-- Relay Ingest, slice I-3, step 1 (D-34): where a project's source may go, and what an
-- ingestion run may spend. Both are the Product Owner's, with their passphrase.

-- A standing approval: the source of this project may be given to this provider, until
-- a stated time. Every change is a new revision: given, replaced, widened, narrowed,
-- withdrawn. The latest revision is the one that stands, if it is in force and not past
-- its time. A package is assembled under one revision and sent only under that same one.
CREATE TABLE ingest_source_approvals (
    project_id       text NOT NULL REFERENCES projects,
    provider         text NOT NULL,
    revision         integer NOT NULL CHECK (revision > 0),
    standing         text NOT NULL CHECK (standing IN ('in_force', 'withdrawn')),
    -- Whether it covers uncommitted source that a run kept, besides what is committed.
    with_uncommitted boolean NOT NULL,
    stated_by        text NOT NULL,
    stated_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Null for a withdrawal, which has no time to run to.
    until            timestamptz,
    PRIMARY KEY (project_id, provider, revision),
    CHECK ((standing = 'in_force') = (until IS NOT NULL))
);

-- A run's allowance of ingestion calls. A limit on calls always, once one is set; on
-- cost in US dollars at API prices, optionally (D-31). No allowance is no call.
ALTER TABLE ingestion_runs ADD COLUMN call_limit integer CHECK (call_limit >= 0);
ALTER TABLE ingestion_runs ADD COLUMN cost_limit_usd numeric CHECK (cost_limit_usd >= 0);
-- Each time the allowance is set, so that a decision prepared against one is stale
-- against another.
ALTER TABLE ingestion_runs ADD COLUMN allowance_revision integer NOT NULL DEFAULT 0;
-- Calls admitted against the allowance, whatever became of them.
ALTER TABLE ingestion_runs ADD COLUMN calls_admitted integer NOT NULL DEFAULT 0;
