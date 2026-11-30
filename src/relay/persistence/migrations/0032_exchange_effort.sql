-- How hard the counterpart is asked to reason, fixed when an exchange starts with its
-- provider and model (specification 5.2: its highest configured reasoning profile). Null
-- for an exchange started before: its calls are made as they were, with none named.
ALTER TABLE exchanges ADD COLUMN effort text;
