-- Explicit current-cycle experiment; existing accounts retain their policies.
ALTER TABLE grid_run_symbols ADD COLUMN adaptive_ladder_enabled boolean NOT NULL DEFAULT false;
