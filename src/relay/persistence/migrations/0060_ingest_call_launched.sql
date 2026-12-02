-- Relay Ingest, slice I-3, after its second review as built (I-3-B2.6). Whether a call
-- was launched is said from one durable fact, `launched_at`. For calls recorded before
-- that column, it is filled in where the record establishes a launch: a provider that
-- answered was launched, and so was one whose process was written down. Where the
-- record cannot decide, it stays empty, and is shown as not known.
UPDATE ingest_calls SET launched_at = started_at
 WHERE launched_at IS NULL
   AND (state IN ('returned', 'applied', 'unusable', 'gave_nothing') OR process_group IS NOT NULL);
