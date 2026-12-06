-- Opening freeze: freeze own opening orders while the native
-- liquidation distance is <= 3%, resume on the original levels once > 5%.
-- One rule for LONG, SHORT and Neutral. Additive; running runs stay off.
-- Never queue behind running grid work: fail fast instead of blocking the worker.
SET LOCAL lock_timeout = '5s';
ALTER TABLE neutral_grid_runs ADD COLUMN IF NOT EXISTS opening_freeze jsonb;
ALTER TABLE grid_run_symbols ADD COLUMN IF NOT EXISTS opening_freeze jsonb;
ALTER TABLE grid_run_symbols ADD COLUMN IF NOT EXISTS opening_freeze_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols DROP CONSTRAINT IF EXISTS grid_run_symbols_buy_pause_origin_check;
ALTER TABLE grid_run_symbols ADD CONSTRAINT grid_run_symbols_buy_pause_origin_check
    CHECK (buy_pause_origin IN ('NONE','MANUAL','AUTO','STREAK','PROTECTION'));
ALTER TABLE neutral_grid_runs DROP CONSTRAINT IF EXISTS neutral_grid_runs_short_pause_origin_check;
ALTER TABLE neutral_grid_runs ADD CONSTRAINT neutral_grid_runs_short_pause_origin_check
    CHECK (short_pause_origin IN ('NONE','MANUAL','STREAK','PROTECTION'));
