ALTER TABLE neutral_grid_orders ADD COLUMN time_in_force text
    CHECK (time_in_force IS NULL OR time_in_force IN ('PostOnly','FOK'));
ALTER TABLE neutral_grid_runs ADD COLUMN short_profit_exit_state jsonb NOT NULL DEFAULT '{}';
