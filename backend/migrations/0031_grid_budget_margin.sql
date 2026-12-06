-- Existing cycles opt in explicitly; newly admitted symbols use budget protection.
ALTER TABLE grid_run_symbols ADD COLUMN budget_margin_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ALTER COLUMN budget_margin_enabled SET DEFAULT true;
CREATE TABLE grid_budget_margin_allocations (
    run_id uuid NOT NULL REFERENCES grid_runs(id),
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    status text NOT NULL CHECK (status IN ('SUBMITTING','CONFIRMED','REJECTED','UNCERTAIN','NOT_REQUIRED')),
    amount_usdt numeric(38,18) NOT NULL,
    wallet_before_usdt numeric(38,18) NOT NULL,
    buy_reserve_usdt numeric(38,18) NOT NULL,
    fee_reserve_usdt numeric(38,18) NOT NULL,
    extra_before_usdt numeric(38,18) NOT NULL,
    error_text text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id,symbol,cycle_number)
);
