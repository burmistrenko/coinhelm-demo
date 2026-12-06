-- Optional first-cycle maker entry; NULL preserves existing market behavior.
ALTER TABLE grid_config_symbols ADD COLUMN entry_price numeric CHECK (entry_price > 0);
ALTER TABLE grid_account_config_symbols ADD COLUMN entry_price numeric CHECK (entry_price > 0);
ALTER TABLE grid_run_symbols ADD COLUMN entry_price numeric CHECK (entry_price > 0);
