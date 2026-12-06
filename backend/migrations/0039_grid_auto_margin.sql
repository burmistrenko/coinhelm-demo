-- Opt-in only. Existing grids never acquire authority to spend free funds.
ALTER TABLE grid_configs ADD COLUMN auto_margin_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_account_configs ADD COLUMN auto_margin_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN auto_margin_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN auto_margin_state jsonb;
CREATE TABLE grid_auto_margin_transfers (
 id bigserial PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES grid_runs(id),
 symbol text NOT NULL,
 cycle_number integer NOT NULL,
 status text NOT NULL CHECK (status IN ('SUBMITTING','UNCERTAIN','REJECTED','ACCEPTED','CONFIRMED')),
 amount_usdt numeric NOT NULL CHECK (amount_usdt > 0),
 facts jsonb NOT NULL,
 error_text text,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_auto_margin_pending ON grid_auto_margin_transfers(run_id,symbol,cycle_number)
 WHERE status IN ('SUBMITTING','UNCERTAIN','ACCEPTED');
