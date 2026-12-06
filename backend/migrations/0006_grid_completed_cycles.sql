CREATE TABLE grid_completed_cycles (
    run_id uuid NOT NULL REFERENCES grid_runs(id) ON DELETE CASCADE,
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    status text NOT NULL,
    completed_cells integer NOT NULL,
    grid_profit_usdt numeric(38, 18) NOT NULL,
    final_close_order_id text,
    final_close_pnl_usdt numeric(38, 18),
    close_method text,
    started_at timestamptz NOT NULL,
    stopped_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, symbol, cycle_number)
);

CREATE INDEX grid_completed_cycles_stopped_idx
    ON grid_completed_cycles (stopped_at DESC);
