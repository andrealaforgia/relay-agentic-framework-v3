-- A claim whose answer was never seen names only the identity proposed for its grant,
-- kept apart from any grant found (S5-S1-2.6). 0037 shipped without it in a build under
-- review, so it is added here rather than there (S5-S1-3.2).
ALTER TABLE handling_failures ADD COLUMN grant_proposed uuid;

-- A handling of an entry, from before it starts until it is resolved: by succeeding, or
-- by its failure being recorded under the same identity. One that a live worker has not
-- resolved is that worker's to resolve, and another worker leaves the entry to it, so
-- that an entry due for burial is not handled again in between (S5-S1-3.1).
CREATE TABLE handling_attempts (
    attempt_id uuid PRIMARY KEY,
    stream text NOT NULL,
    consumer_group text NOT NULL,
    entry_id text NOT NULL,
    worker_id uuid NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX handling_attempts_of_an_entry ON handling_attempts (stream, consumer_group, entry_id);
