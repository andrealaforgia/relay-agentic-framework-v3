-- A call that ended giving nothing, counted against the policy revision that admitted
-- it: marked once, where it first becomes one, so that what counts is decided where the
-- ending is classified and not again by whoever reads the count (S6-S2-1.2).
ALTER TABLE invocations ADD COLUMN autonomy_failure boolean NOT NULL DEFAULT false;
