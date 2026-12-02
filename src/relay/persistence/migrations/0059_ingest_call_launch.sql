-- Relay Ingest, slice I-3, after its first review as built.
--
-- Whether a call's provider was ever launched, and when: what was admitted to be given
-- is one thing, and what a provider had available is another (I-3-B1.8).
ALTER TABLE ingest_calls ADD COLUMN launched_at timestamptz;
-- On which host the provider's process is: a process is ended only by a recovery on the
-- host it runs on (I-3-B1.3).
ALTER TABLE ingest_calls ADD COLUMN process_host text;
-- When the provider's process was seen to be gone. Null while that is owed: a provider
-- whose end could not be established is looked for again by every recovery.
ALTER TABLE ingest_calls ADD COLUMN provider_ended_at timestamptz;
