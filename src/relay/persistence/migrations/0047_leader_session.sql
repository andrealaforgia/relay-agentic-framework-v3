-- The database session that opened the installation's current term: the one whose lock
-- on the installation authorises that term's control plane. A lock held by another
-- session, a successor that has taken the installation and not yet opened its term,
-- authorises nothing done under the old term (S5-S3-2.1).
ALTER TABLE installation ADD COLUMN leader_pid integer;
