ALTER TABLE market_analyses
    ADD COLUMN facts jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN prompt text,
    ADD COLUMN ai_error text;
