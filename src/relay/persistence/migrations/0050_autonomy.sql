-- Slice 6, step 2: bounded autonomy.

-- The Analyst's verdict on a sealed list, beside the statement. Null for an assessment
-- made before the field existed: such a one never lets a policy approve (S6-1.6).
ALTER TABLE story_assessments ADD COLUMN verdict text
    CHECK (verdict IN ('met', 'not_met', 'inconclusive'));

-- A feature's policy, a row per revision. At most one is on. What it has consumed is
-- kept with it: a request sent again renews nothing (S6-3.5).
CREATE TABLE autonomy_policies (
    policy_id        uuid PRIMARY KEY,
    project_id       text NOT NULL,
    feature_id       text NOT NULL,
    revision         integer NOT NULL CHECK (revision > 0),
    -- on: in force. off: turned off, or replaced. ended: a limit was reached.
    state            text NOT NULL CHECK (state IN ('on', 'off', 'ended')),
    stories_limit    integer NOT NULL CHECK (stories_limit > 0),
    hours_limit      numeric CHECK (hours_limit > 0),
    cost_limit_usd   numeric CHECK (cost_limit_usd >= 0),
    retries_limit    integer CHECK (retries_limit >= 0),
    findings_limit   integer CHECK (findings_limit >= 0),
    set_by           text NOT NULL,
    set_at           timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- set_at plus the hours, by the database's clock.
    deadline         timestamptz,
    stories_approved integer NOT NULL DEFAULT 0,
    ended_at         timestamptz,
    ended_because    text,
    UNIQUE (project_id, feature_id, revision),
    FOREIGN KEY (project_id, feature_id) REFERENCES features
);

CREATE UNIQUE INDEX one_policy_in_force ON autonomy_policies (project_id, feature_id)
    WHERE state = 'on';

-- The revision in force when a call was admitted: what its cost and its failure count
-- under, whenever they come to be known (S6-2.6).
ALTER TABLE invocations ADD COLUMN autonomy_policy uuid REFERENCES autonomy_policies;

-- The policy revision a gate was decided under, when a policy decided it.
ALTER TABLE gates ADD COLUMN decided_under uuid REFERENCES autonomy_policies;
ALTER TABLE gates ADD COLUMN decided_by text;
ALTER TABLE gates ADD COLUMN decided_at timestamptz;

-- When a finding was first raised, for a policy's limit on findings, which counts those
-- raised since it was set. Findings on record before this are of before any policy.
ALTER TABLE findings ADD COLUMN raised_at timestamptz NOT NULL DEFAULT clock_timestamp();
ALTER TABLE exchange_findings ADD COLUMN raised_at timestamptz NOT NULL DEFAULT clock_timestamp();
