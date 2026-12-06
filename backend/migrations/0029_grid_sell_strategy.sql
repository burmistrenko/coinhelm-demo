-- Existing running policies remain source-bound. Historical snapshots stay untouched.
ALTER TABLE grid_config_symbols ADD COLUMN sell_strategy text NOT NULL DEFAULT 'OWN_SOURCE'
    CHECK (sell_strategy IN ('OWN_SOURCE', 'POSITION_AVERAGE'));
ALTER TABLE grid_account_config_symbols ADD COLUMN sell_strategy text NOT NULL DEFAULT 'OWN_SOURCE'
    CHECK (sell_strategy IN ('OWN_SOURCE', 'POSITION_AVERAGE'));
ALTER TABLE grid_run_symbols ADD COLUMN sell_strategy text NOT NULL DEFAULT 'OWN_SOURCE'
    CHECK (sell_strategy IN ('OWN_SOURCE', 'POSITION_AVERAGE'));
