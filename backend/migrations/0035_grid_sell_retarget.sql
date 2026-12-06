-- Preserve existing trading policies until explicitly opted in.
ALTER TABLE grid_run_symbols ADD COLUMN sell_retarget_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ALTER COLUMN sell_retarget_enabled SET DEFAULT true;
