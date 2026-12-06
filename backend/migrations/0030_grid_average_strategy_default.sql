-- Defaults apply to new rows only. Preserve all explicit and historical policies.
ALTER TABLE grid_config_symbols ALTER COLUMN sell_strategy SET DEFAULT 'POSITION_AVERAGE';
ALTER TABLE grid_account_config_symbols ALTER COLUMN sell_strategy SET DEFAULT 'POSITION_AVERAGE';
ALTER TABLE grid_run_symbols ALTER COLUMN sell_strategy SET DEFAULT 'POSITION_AVERAGE';
