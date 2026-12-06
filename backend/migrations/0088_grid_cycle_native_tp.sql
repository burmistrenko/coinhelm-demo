ALTER TABLE neutral_grid_runs ADD COLUMN cycle_native_tp_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE neutral_grid_runs ALTER COLUMN cycle_native_tp_enabled SET DEFAULT true;
ALTER TABLE neutral_grid_runs ADD COLUMN cycle_tp_state jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE neutral_grid_runs ADD COLUMN cycle_risk_budget_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE neutral_grid_runs ADD COLUMN cycle_risk_state jsonb NOT NULL DEFAULT '{}'::jsonb;
