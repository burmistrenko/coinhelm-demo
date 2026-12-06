ALTER TABLE grid_run_symbols ADD COLUMN automation_controls jsonb NOT NULL DEFAULT '{"extra_buy":true,"extra_sell":true,"shift_buy":true,"shift_sell":true}';
ALTER TABLE grid_run_symbols ADD COLUMN automation_revision integer NOT NULL DEFAULT 0;
CREATE TABLE grid_automation_changes (
 id bigserial PRIMARY KEY, run_id uuid NOT NULL REFERENCES grid_runs(id), symbol text NOT NULL,
 cycle_generation uuid NOT NULL, user_id uuid NOT NULL REFERENCES users(id),
 control text NOT NULL, enabled boolean NOT NULL, revision integer NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
