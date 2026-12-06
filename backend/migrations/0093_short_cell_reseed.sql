-- SHORT's optional mirror of ordinary LONG supplementary-cell restoration.
ALTER TABLE neutral_grid_runs ADD COLUMN short_reseed_state jsonb NOT NULL DEFAULT '{}'::jsonb;
