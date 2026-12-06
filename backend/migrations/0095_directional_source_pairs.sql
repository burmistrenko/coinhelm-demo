-- New user-selectable paired mode; no existing strategies or orders migrate.
ALTER TABLE grid_config_symbols DROP CONSTRAINT grid_config_average_only;
ALTER TABLE grid_account_config_symbols DROP CONSTRAINT grid_account_config_average_only;
ALTER TABLE grid_config_symbols DROP CONSTRAINT grid_config_symbols_sell_strategy_check;
ALTER TABLE grid_account_config_symbols DROP CONSTRAINT grid_account_config_symbols_sell_strategy_check;
ALTER TABLE grid_run_symbols DROP CONSTRAINT grid_run_symbols_sell_strategy_check;
ALTER TABLE grid_config_symbols ADD CHECK (sell_strategy IN ('OWN_SOURCE','POSITION_AVERAGE','SOURCE_PAIRS_V1'));
ALTER TABLE grid_account_config_symbols ADD CHECK (sell_strategy IN ('OWN_SOURCE','POSITION_AVERAGE','SOURCE_PAIRS_V1'));
ALTER TABLE grid_run_symbols ADD CHECK (sell_strategy IN ('OWN_SOURCE','POSITION_AVERAGE','SOURCE_PAIRS_V1'));
