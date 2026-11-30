-- Why a review waits for the Product Owner, and since when: for want of a counterpart
-- (which a worker that appears can end), because its allowance is used, or because the
-- Product Owner set its call aside. A decision about it is held to this occasion of
-- waiting, and to no earlier one that looked the same (S4-S3B-1.5, 1.6).
ALTER TABLE exchanges ADD COLUMN waiting_for text
    CHECK (waiting_for IN ('counterpart', 'allowance', 'set_aside'));
ALTER TABLE exchanges ADD COLUMN waiting_since timestamptz;
-- How long a round of this review waits for a counterpart worker, fixed when it starts as
-- the rest of its profile is (S4-S3B-1.12). Null for one started before: the policy's.
ALTER TABLE exchanges ADD COLUMN patience integer;
