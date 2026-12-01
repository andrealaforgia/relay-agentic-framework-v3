-- What a role's stream could not carry (slice 5, step 1). An entry, not a message: a
-- message announced again is a new entry, and each is dealt with on its own. Its fields
-- are kept as Redis held them, bytes that need not be text, name and value in turn.
CREATE TABLE dead_letters (
    stream text NOT NULL,
    consumer_group text NOT NULL,
    entry_id text NOT NULL,
    project_id text NOT NULL REFERENCES projects,
    message_id uuid,
    fields bytea[] NOT NULL,
    why text NOT NULL,
    worker_id uuid,
    buried_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (stream, consumer_group, entry_id)
);

-- Each time this Relay's handling of an entry raised, with the grant the handler held:
-- given back at that failure if it owned nothing (S5-3.1). A failure has its identity
-- before it is written, so a write whose outcome was not seen is made again as itself.
-- A claim whose answer was never seen names only the identity proposed for its grant,
-- kept apart from any grant found (S5-S1-2.6).
CREATE TABLE handling_failures (
    failure_id uuid PRIMARY KEY,
    stream text NOT NULL,
    consumer_group text NOT NULL,
    entry_id text NOT NULL,
    grant_id uuid,
    grant_proposed uuid,
    worker_id uuid NOT NULL,
    why text NOT NULL,
    failed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX handling_failures_of_an_entry ON handling_failures (stream, consumer_group, entry_id);
