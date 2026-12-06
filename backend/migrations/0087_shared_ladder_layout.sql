-- Durable logical rung identity, independent of temporary order prices/snapshots.
ALTER TABLE neutral_grid_runs ADD COLUMN IF NOT EXISTS grid_shift_state jsonb NOT NULL DEFAULT '{}'::jsonb;
