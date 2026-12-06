ALTER TABLE grid_configs ADD COLUMN downside_protection_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_configs ADD COLUMN downside_profit_buffer_pct numeric(18,8) NOT NULL DEFAULT 0 CHECK (downside_profit_buffer_pct >= 0 AND downside_profit_buffer_pct <= 100);
ALTER TABLE grid_account_configs ADD COLUMN downside_protection_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_account_configs ADD COLUMN downside_profit_buffer_pct numeric(18,8) NOT NULL DEFAULT 0 CHECK (downside_profit_buffer_pct >= 0 AND downside_profit_buffer_pct <= 100);
ALTER TABLE grid_run_symbols ADD COLUMN downside_protection_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN downside_profit_buffer_pct numeric(18,8) NOT NULL DEFAULT 0 CHECK (downside_profit_buffer_pct >= 0 AND downside_profit_buffer_pct <= 100);
ALTER TABLE grid_run_symbols ADD COLUMN downside_protection_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE grid_run_symbols ADD COLUMN downside_protection_state jsonb;
