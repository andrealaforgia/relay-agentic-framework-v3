-- What stopped a worker launching, kept per runtime boundary rather than per executable:
-- two reviews served through one binary under different profiles are two runtimes, and
-- one's admission says nothing of the other's (S5-S2B-1.3). The table 0042 made held
-- only what that build's tests wrote, and is made again. With it, what a later check
-- needs to work out the runtime as it is then: the executable, the policy stated, and
-- the confinement of the call (S5-S2B-1.4); and the remedy, which depends on the role
-- and the review (S5-S2B-1.6).
DROP TABLE worker_faults;
CREATE TABLE worker_faults (
    worker_id uuid NOT NULL REFERENCES workers,
    boundary text NOT NULL,
    executable text NOT NULL,
    remote_policy text,
    confinement jsonb NOT NULL,
    kind text NOT NULL CHECK (kind IN ('missing', 'no_pass')),
    why text NOT NULL,
    remedy text NOT NULL,
    counterpart boolean NOT NULL,
    feature_id text,
    project_id text NOT NULL REFERENCES projects,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    checked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cleared_at timestamptz,
    PRIMARY KEY (worker_id, boundary)
);
