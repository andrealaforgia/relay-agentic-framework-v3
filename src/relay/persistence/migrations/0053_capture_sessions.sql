-- Slice 8: the log tail. A capture session is the Product Owner's permission to tail one
-- project's calls, at one level, until a stated time: the unit every decision, every line
-- and every stream of lines refers to, by project and revision (D-26, D-28).
CREATE TABLE capture_sessions (
    project_id       text NOT NULL REFERENCES projects,
    revision         integer NOT NULL CHECK (revision > 0),
    -- activity: named events, and nothing anyone wrote. text: with what was written,
    -- redacted.
    level            text NOT NULL CHECK (level IN ('activity', 'text')),
    enabled_by       text NOT NULL,
    enabled_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    ends_at          timestamptz NOT NULL,
    -- Turned off, or replaced by another: before its end. Null for one that ran, or is
    -- running, to its end.
    ended_at         timestamptz,
    ended_because    text,
    -- The term of the broker its stream was closed in, once that has been done there.
    -- A close on one broker says nothing of another (S8-3.2).
    closed_in_broker integer,
    PRIMARY KEY (project_id, revision),
    CHECK (ends_at > enabled_at)
);
