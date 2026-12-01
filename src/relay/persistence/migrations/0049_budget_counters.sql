-- What a provider counted under names of its own (Codex's counters), summed per name
-- over a budget's period and shown beside its token limit, never added into it: their
-- overlap with Claude's four counters is not established (S6-1.3, S6-S1-1.1).
ALTER TABLE budgets ADD COLUMN provider_counters jsonb NOT NULL DEFAULT '{}';
