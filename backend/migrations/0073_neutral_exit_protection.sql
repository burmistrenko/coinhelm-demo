ALTER TABLE neutral_grid_runs
    ADD COLUMN take_profit_pct numeric CHECK (take_profit_pct > 0 AND take_profit_pct < 100),
    ADD COLUMN stop_loss_pct numeric CHECK (stop_loss_pct > 0 AND stop_loss_pct < 100),
    ADD COLUMN protection_revision bigint NOT NULL DEFAULT 0,
    ADD COLUMN protection_trigger jsonb;
