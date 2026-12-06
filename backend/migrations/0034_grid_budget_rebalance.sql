-- Existing live cycles retain their previous one-off policy.
ALTER TABLE grid_run_symbols ADD COLUMN budget_margin_rebalance_enabled boolean NOT NULL DEFAULT false;
CREATE TABLE grid_budget_margin_rebalances (
    id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES grid_runs(id),
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    snapshot_key text NOT NULL,
    status text NOT NULL CHECK (status IN ('SUBMITTING','CONFIRMED','UNCERTAIN','REJECTED','NOT_REQUIRED')),
    amount_usdt numeric(38,18) NOT NULL CHECK (amount_usdt >= 0),
    proof jsonb NOT NULL,
    error_text text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id,symbol,cycle_number,snapshot_key)
);
CREATE UNIQUE INDEX grid_budget_rebalance_unresolved
 ON grid_budget_margin_rebalances(run_id,symbol,cycle_number)
 WHERE status IN ('SUBMITTING','UNCERTAIN','REJECTED');
