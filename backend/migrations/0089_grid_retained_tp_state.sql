ALTER TABLE grid_run_symbols ADD COLUMN native_tp_state jsonb NOT NULL DEFAULT '{}';
ALTER TABLE grid_run_symbols ADD COLUMN retained_native_tp_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ALTER COLUMN retained_native_tp_enabled SET DEFAULT true;
