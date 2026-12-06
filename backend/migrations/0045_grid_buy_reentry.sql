-- Scoped opt-in; no existing/new cycle is silently changed.
ALTER TABLE grid_run_symbols ADD COLUMN buy_reentry_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN buy_reentry_state jsonb;
ALTER TABLE grid_orders ADD COLUMN buy_reentry_quote jsonb;
