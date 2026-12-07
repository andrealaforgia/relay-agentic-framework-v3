-- Ingest, slice I-9 (C-3). Every response to a review item is kept, as a revision, in the
-- transaction that judges it: a later response no longer overwrites what an earlier one
-- said. A review attempt's manifest records the digest of the response it was shown,
-- so which revision a reviewer saw is known from the revision's own response. Items answered before this
-- migration keep only their latest response, recorded here as revision 1 and marked so.
CREATE TABLE ingest_review_item_responses (
    item_id     uuid NOT NULL REFERENCES ingest_review_items,
    revision    integer NOT NULL CHECK (revision > 0),
    response    jsonb NOT NULL,
    -- Whether earlier revisions of it were lost to an overwrite before this was kept.
    earlier_unavailable boolean NOT NULL DEFAULT false,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (item_id, revision)
);

INSERT INTO ingest_review_item_responses (item_id, revision, response, earlier_unavailable)
SELECT item_id, 1, response, true
FROM ingest_review_items WHERE response IS NOT NULL;
