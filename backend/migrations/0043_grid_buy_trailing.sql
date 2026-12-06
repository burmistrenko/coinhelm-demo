-- Existing cycles remain unchanged unless explicitly enabled.
ALTER TABLE grid_run_symbols ADD COLUMN buy_trailing_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN buy_trailing_state jsonb;
ALTER TABLE grid_run_symbols ADD COLUMN buy_trailing_floor numeric;
-- Freeze a moved BUY's own response level; never reprice its paired SELL from old geometry.
ALTER TABLE grid_orders ADD COLUMN response_price numeric;
CREATE TABLE grid_buy_trails (
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES grid_runs(id), symbol text NOT NULL,
 cycle_number integer NOT NULL, status text NOT NULL, plan jsonb NOT NULL, proof jsonb NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON grid_buy_trails(run_id,symbol,cycle_number,created_at DESC);
