-- Slice 6, step 1. A budget: what a scope may use, as Relay measures it, set by the
-- Product Owner. Cost is in US dollars at API prices, and is not money (D-20, D-22).
-- Its period runs from when it is first set: changing its limits keeps what was used.
CREATE TABLE budgets (
    budget_id uuid PRIMARY KEY,
    project_id text NOT NULL REFERENCES projects,
    scope text NOT NULL CHECK (scope IN ('project', 'feature', 'story')),
    -- The feature's or the story's identity; empty for the project's own.
    scope_id text NOT NULL DEFAULT '',
    revision integer NOT NULL DEFAULT 1,
    -- Calls are the one thing always measurable, so every budget bounds them.
    calls_limit integer NOT NULL CHECK (calls_limit >= 0),
    cost_limit_usd numeric CHECK (cost_limit_usd >= 0),
    tokens_limit bigint CHECK (tokens_limit >= 0),
    calls_used integer NOT NULL DEFAULT 0,
    -- What is known: the provider's figure, else Relay's estimate.
    cost_used_usd numeric NOT NULL DEFAULT 0,
    -- From complete reports of Claude's four counters, summed.
    tokens_used bigint NOT NULL DEFAULT 0,
    -- Never zero by silence (PO-9): how much of the above is not known.
    calls_of_unknown_cost integer NOT NULL DEFAULT 0,
    calls_with_incomplete_tokens integer NOT NULL DEFAULT 0,
    -- The occasion it is exhausted by now; null while it is available.
    occasion_id uuid,
    set_by text NOT NULL,
    set_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (project_id, scope, scope_id)
);

-- Each time a budget goes from available to exhausted: one event, one thing for a
-- person to decide, until it is raised or its scope is cancelled.
CREATE TABLE budget_occasions (
    occasion_id uuid PRIMARY KEY,
    budget_id uuid NOT NULL REFERENCES budgets,
    project_id text NOT NULL REFERENCES projects,
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_at timestamptz,
    closed_by text
);
ALTER TABLE budgets ADD FOREIGN KEY (occasion_id) REFERENCES budget_occasions;

-- A call is bound, where it is admitted, to the budgets then in force for its scopes.
-- What it turns out to have used is added to those, once, whenever it is known.
CREATE TABLE budget_draws (
    budget_id uuid NOT NULL REFERENCES budgets,
    -- An invocation's identity, or a session turn's.
    call_id uuid NOT NULL,
    settled boolean NOT NULL DEFAULT false,
    PRIMARY KEY (budget_id, call_id)
);

-- What stops work in a scope now names a budget that is used up, beside a pause and an
-- open question: the one place that says so, for SQL and for code alike.
CREATE OR REPLACE FUNCTION standing(project text, feature text, story text) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN f.closed_by = 'cancelled' THEN 'cancelled'
        WHEN EXISTS (SELECT 1 FROM stories s WHERE s.project_id = f.project_id
                     AND s.story_id = story AND s.state IN ('rejected', 'withdrawn'))
            THEN 'cancelled'
        ELSE nullif(concat_ws(', and ', f.closed_by, (
            SELECT 'waiting on question ' || string_agg(q.question_id::text, ', ' ORDER BY q.asked_at)
            FROM questions q
            WHERE q.project_id = f.project_id AND q.feature_id = f.feature_id
              AND q.state = 'open' AND (q.scope_story = '' OR q.scope_story = story)
        ), (
            SELECT string_agg(
                'the budget of ' || CASE b.scope WHEN 'project' THEN 'the project'
                                    ELSE b.scope || ' ' || b.scope_id END || ' is used up',
                ', and ' ORDER BY b.scope, b.scope_id)
            FROM budgets b
            WHERE b.project_id = f.project_id AND b.occasion_id IS NOT NULL
              AND (b.scope = 'project'
                   OR (b.scope = 'feature' AND b.scope_id = f.feature_id)
                   OR (b.scope = 'story' AND b.scope_id = story))
        )), '')
    END
    FROM features f WHERE f.project_id = project AND f.feature_id = feature
$$;
