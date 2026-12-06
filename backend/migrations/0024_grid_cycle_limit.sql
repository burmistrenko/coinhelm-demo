ALTER TABLE grid_configs ADD COLUMN max_cycles integer CHECK (max_cycles >= 1);
ALTER TABLE grid_account_configs ADD COLUMN max_cycles integer CHECK (max_cycles >= 1);
ALTER TABLE grid_run_symbols ADD COLUMN cycle_limit integer CHECK (cycle_limit >= 1),
    ADD COLUMN cycle_start_number integer NOT NULL DEFAULT 0;
