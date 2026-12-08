-- Ingest, slice I-10 as built, round three (I-10-B3.5, B3.6, B3.7, B3.8).

-- A discovery refused for its allowance under the previous version, whose request kept
-- the selection it asked for as a list, was set aside by 0083 with the operations whose
-- selection could not be read back. Its request says what it was: it is owed again,
-- under the key that selection makes now (I-10-B3.6).
UPDATE ingest_operations o SET
    state = 'requested',
    key = k.key,
    selection = k.scopes,
    why = 'asked for before Relay was upgraded, and not yet made',
    updated_at = clock_timestamp()
FROM (
    SELECT DISTINCT ON (o2.operation_id) o2.operation_id, r.asked->'scopes' AS scopes,
           split_part(o2.key, ':', 1) || ':' || CASE
               WHEN jsonb_array_length(r.asked->'scopes') = 0 THEN '.'
               ELSE (SELECT string_agg(replace(replace(s, '\', '\\'), ',', '\,'), ','
                                       ORDER BY s COLLATE "C")
                     FROM jsonb_array_elements_text(r.asked->'scopes') s) END AS key
    FROM ingest_operations o2
    JOIN ingest_requests r ON r.operation_id = o2.operation_id
    WHERE o2.state = 'superseded' AND o2.attempt IS NULL AND o2.kind = 'discovery'
      AND o2.why LIKE 'its selection could not be read back with certainty%'
      AND r.kind = 'discovery' AND r.asked IS NOT NULL
      AND jsonb_typeof(r.asked->'scopes') = 'array' AND r.asked->>'run' = o2.run_id::text
    ORDER BY o2.operation_id, r.made_at
) k
WHERE o.operation_id = k.operation_id
  AND NOT EXISTS (SELECT 1 FROM ingest_operations x WHERE x.run_id = o.run_id
                  AND x.kind = o.kind AND x.key = k.key);

-- An operation with an attempt that 0083 could not key again, because the key its
-- selection makes now was already another operation's, is set aside: kept under its old
-- key, it would answer a request of other files with its receipt (I-10-B3.5).
UPDATE ingest_operations o SET
    state = 'superseded',
    key = o.key || ' (set aside at the upgrade: ' || o.operation_id::text || ')',
    why = 'when Relay was upgraded, its key was found to be another selection''s: its '
          'attempts are kept, and another operation is that selection now',
    updated_at = clock_timestamp()
FROM (
    SELECT o2.operation_id,
           split_part(o2.key, ':', 1) || ':' || CASE
               WHEN jsonb_array_length(c.scopes) = 0 THEN '.'
               ELSE (SELECT string_agg(replace(replace(s, '\', '\\'), ',', '\,'), ','
                                       ORDER BY s COLLATE "C")
                     FROM jsonb_array_elements_text(c.scopes) s) END AS key
    FROM ingest_operations o2 JOIN ingest_calls c ON c.call_id = o2.attempt
    WHERE o2.kind = 'discovery' AND o2.key NOT LIKE '% (set aside at the upgrade: %'
) k
WHERE o.operation_id = k.operation_id AND o.key <> k.key
  AND EXISTS (SELECT 1 FROM ingest_operations x WHERE x.run_id = o.run_id
              AND x.kind = o.kind AND x.key = k.key AND x.operation_id <> o.operation_id);

-- An operation never attempted with one selector, or none, has a selection that was
-- read back with certainty: it is keyed as keys are now written, a backslash or a comma
-- escaped, so that a resume finds it under the key it asks with (I-10-B3.6).
UPDATE ingest_operations o SET key = k.key, updated_at = clock_timestamp()
FROM (
    SELECT o2.operation_id,
           split_part(o2.key, ':', 1) || ':' || CASE
               WHEN jsonb_array_length(o2.selection) = 0 THEN '.'
               ELSE (SELECT string_agg(replace(replace(s, '\', '\\'), ',', '\,'), ','
                                       ORDER BY s COLLATE "C")
                     FROM jsonb_array_elements_text(o2.selection) s) END AS key
    FROM ingest_operations o2
    WHERE o2.kind = 'discovery' AND o2.attempt IS NULL AND o2.state IN ('requested', 'owed')
      AND jsonb_array_length(o2.selection) <= 1
) k
WHERE o.operation_id = k.operation_id AND o.key <> k.key
  AND NOT EXISTS (SELECT 1 FROM ingest_operations x WHERE x.run_id = o.run_id
                  AND x.kind = o.kind AND x.key = k.key);

-- A discovery request that 0083 held to its call, where that call was a retry of a kept
-- attempt: it asked for that retry, and is held to it (I-10-B3.7). Before `--again`
-- there was no other way to make another attempt after a kept one.
UPDATE ingest_requests r SET asked = jsonb_set(r.asked, '{retry}', to_jsonb(p.previous))
FROM (
    SELECT a.call, lag(a.call) OVER (PARTITION BY o.operation_id ORDER BY a.n) AS previous
    FROM ingest_operations o,
         jsonb_array_elements_text(o.attempts) WITH ORDINALITY AS a(call, n)
) p
JOIN ingest_calls kept ON kept.call_id::text = p.previous AND kept.state = 'kept'
WHERE r.kind = 'discovery' AND r.asked IS NOT NULL AND r.asked->>'retry' IS NULL
  AND r.made->>'call' = p.call;

-- An attempt made before I-10 whose end is uncertain holds its operation bound, whether
-- a resume refused for allowance left it owed or requested (C-7, I-10-B3.8).
UPDATE ingest_operations o SET state = 'bound', why = NULL, updated_at = clock_timestamp()
FROM ingest_calls c
WHERE c.call_id = o.attempt AND c.state = 'uncertain' AND NOT c.lease_rule
  AND o.state = 'requested';
