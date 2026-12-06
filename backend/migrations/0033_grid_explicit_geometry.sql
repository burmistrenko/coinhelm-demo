-- NULL retains original range geometry for existing cycles/settings.
ALTER TABLE grid_configs ADD COLUMN geometry_parameters jsonb;
ALTER TABLE grid_account_configs ADD COLUMN geometry_parameters jsonb;
ALTER TABLE grid_run_symbols ADD COLUMN geometry_parameters jsonb;
