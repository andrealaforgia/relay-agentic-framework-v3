-- Relay Ingest, slice I-3, after its third review as built (I-3-B3.3). A call whose
-- provider's end is not established holds its run: no other call is admitted for the
-- run until it is. So `provider_ended_at` is filled in wherever the record establishes
-- it: a call that the adapter returned from had its provider ended by the adapter, and
-- one that never started had none.
UPDATE ingest_calls SET provider_ended_at = ended_at
 WHERE provider_ended_at IS NULL
   AND state IN ('returned', 'applied', 'unusable', 'gave_nothing', 'not_started');
