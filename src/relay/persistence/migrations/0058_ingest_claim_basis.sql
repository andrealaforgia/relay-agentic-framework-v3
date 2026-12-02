-- Relay Ingest, slice I-3, step 4: what a claim is a claim about. `implemented`: what
-- the code does. `documented_intent`: what a document says is meant. Null where it was
-- not said: a claim recorded before this, or handed in without it. Nothing is
-- attributed to a claim that did not say (I-3-R2.7).
ALTER TABLE ingest_claims ADD COLUMN basis text
    CHECK (basis IN ('implemented', 'documented_intent'));
