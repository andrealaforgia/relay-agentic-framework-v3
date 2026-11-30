-- What a counterpart worker cannot do is said of that worker: two workers of one host can
-- launch different executables, and one's missing pass is not the other's (S4-S3A-3.3).
-- A record only ever takes a worker out of eligibility; one that is dropped here is said
-- again at that worker's next refusal.
DELETE FROM counterpart_unable;
ALTER TABLE counterpart_unable ADD COLUMN worker_id uuid NOT NULL REFERENCES workers;
ALTER TABLE counterpart_unable DROP CONSTRAINT counterpart_unable_pkey;
ALTER TABLE counterpart_unable ADD PRIMARY KEY (exchange_id, worker_id);
