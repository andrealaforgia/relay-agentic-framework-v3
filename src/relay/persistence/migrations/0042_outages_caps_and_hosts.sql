-- Slice 5, step 2b.

-- When a review's rounds being spent was why it went to its gate, or to wait: said once
-- (S5-1.8).
ALTER TABLE exchanges ADD COLUMN cap_reached_at timestamptz;

-- An outage of the control plane's Redis, from the first failure to reach it to the
-- first success after, under the terms that saw each. One at a time.
CREATE TABLE transport_outages (
    outage_id uuid PRIMARY KEY,
    began_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    began_term bigint NOT NULL,
    why text NOT NULL,
    ended_at timestamptz,
    ended_term bigint
);
CREATE UNIQUE INDEX one_outage_open ON transport_outages ((true)) WHERE ended_at IS NULL;

-- The projects an outage touched: those registered when it began. Each project's two
-- events are written, and marked written, one at a time, so that a publication cut short
-- is resumed and never repeated (S5-2.7).
CREATE TABLE outage_projects (
    outage_id uuid NOT NULL REFERENCES transport_outages,
    project_id text NOT NULL REFERENCES projects,
    unreachable_written boolean NOT NULL DEFAULT false,
    restored_written boolean NOT NULL DEFAULT false,
    PRIMARY KEY (outage_id, project_id)
);

-- What a worker found stopped it launching, per runtime (the executable it launches):
-- its CLI missing or not answering, or no pass for its exact runtime. The last
-- observation, kept until a later check or an admission on that runtime clears it
-- (S5-3.5).
CREATE TABLE worker_faults (
    worker_id uuid NOT NULL REFERENCES workers,
    executable text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('missing', 'no_pass')),
    why text NOT NULL,
    boundary text,
    project_id text NOT NULL REFERENCES projects,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cleared_at timestamptz,
    PRIMARY KEY (worker_id, executable)
);
