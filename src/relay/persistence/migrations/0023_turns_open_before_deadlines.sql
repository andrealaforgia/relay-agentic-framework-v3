-- A turn recorded before a turn had a deadline of its own, and still open: its host was
-- of the build before, which allowed a call half an hour and a minute to settle it unless
-- told otherwise. It is given that, from when it started, so that it is recovered as any
-- other: read as one nobody knows the end of once that has passed, and written down as
-- such by the next session. A turn that was settled is not touched.
UPDATE conversation_turns
   SET gives_up_at = started_at + interval '31 minutes'
 WHERE gives_up_at IS NULL AND state = 'intended';
