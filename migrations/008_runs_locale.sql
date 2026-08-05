ALTER TABLE agent_runs
    ADD COLUMN IF NOT EXISTS locale varchar(16) NOT NULL DEFAULT 'en-US';
