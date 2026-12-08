-- Ingest, slice I-10 as built, round two (I-10-B2.4, B2.5, B2.7, B1.13).

-- A review's identity: what makes it this review and no other. Asked for again, it is
-- the review made before, unless the operator says `--again` (C-1, I-10-B2.7). NULL for
-- a review made before this, and for a challenge's investigation.
ALTER TABLE ingest_reviews ADD COLUMN asked jsonb;

-- A discovery request recorded before requests were held to what they asked is held to
-- what its call was: its run, its stage and its selection (I-10-B2.4).
UPDATE ingest_requests r SET asked = jsonb_build_object(
    'run', c.run_id::text, 'stage', c.stage, 'scopes', c.scopes, 'retry', NULL, 'again', false)
FROM ingest_calls c
WHERE r.kind = 'discovery' AND r.asked IS NULL AND c.call_id = (r.made->>'call')::uuid;

-- An operation with an attempt is keyed again from the selection that attempt was
-- given, as keys are now written: a comma or a backslash in a selector escaped, the
-- selectors in code point order (I-10-B2.5).
UPDATE ingest_operations o SET key = k.key, selection = k.scopes
FROM (
    SELECT o2.operation_id, c.scopes,
           split_part(o2.key, ':', 1) || ':' || CASE
               WHEN jsonb_array_length(c.scopes) = 0 THEN '.'
               ELSE (SELECT string_agg(replace(replace(s, '\', '\\'), ',', '\,'), ','
                                       ORDER BY s COLLATE "C")
                     FROM jsonb_array_elements_text(c.scopes) s) END AS key
    FROM ingest_operations o2 JOIN ingest_calls c ON c.call_id = o2.attempt
    WHERE o2.kind = 'discovery'
) k
WHERE o.operation_id = k.operation_id AND o.key <> k.key
  AND NOT EXISTS (SELECT 1 FROM ingest_operations x WHERE x.run_id = o.run_id
                  AND x.kind = o.kind AND x.key = k.key);

-- An operation never attempted whose selection was read back from its key by splitting
-- it at commas may name other files than were asked for: nothing is sent for it until
-- the operator asks again. It is set aside under a key no request makes (I-10-B2.5).
UPDATE ingest_operations SET
    state = 'superseded',
    key = key || ' (set aside at the upgrade: ' || operation_id::text || ')',
    why = 'its selection could not be read back with certainty when Relay was upgraded: '
          'nothing was sent for it. `relay ingest discover --scope ...` asks for it again',
    updated_at = clock_timestamp()
WHERE kind = 'discovery' AND attempt IS NULL AND state IN ('requested', 'owed')
  AND jsonb_array_length(selection) > 1;

-- An attempt made before I-10 whose end is uncertain holds its operation bound: only an
-- explicit retry naming it makes another, once its provider is seen to end or it is
-- released (C-7, I-10-B1.13).
UPDATE ingest_operations o SET state = 'bound', why = NULL, updated_at = clock_timestamp()
FROM ingest_calls c
WHERE c.call_id = o.attempt AND c.state = 'uncertain' AND NOT c.lease_rule AND o.state = 'owed';
