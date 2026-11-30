-- When a worker last saw that it could serve: its lock held, and the Redis it reads the
-- control plane's. A worker alive on another Redis reads no deliveries, and is not a
-- counterpart that can be had (S4-S3A-2.6).
ALTER TABLE workers ADD COLUMN serving_at timestamptz;
