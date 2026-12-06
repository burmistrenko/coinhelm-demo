ALTER TABLE market_analyses ADD COLUMN metadata jsonb NOT NULL DEFAULT '{}'::jsonb;
