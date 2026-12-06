ALTER TABLE grid_run_symbols ADD COLUMN sell_reseed_state jsonb;
CREATE TABLE grid_sell_reseeds (
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES grid_runs(id), symbol text NOT NULL,
 cycle_number integer NOT NULL, cycle_generation uuid NOT NULL,
 status text NOT NULL, order_id uuid NOT NULL REFERENCES grid_orders(id),
 margin_journal_id bigint REFERENCES grid_budget_margin_rebalances(id),
 proof jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_sell_reseeds_one_active ON grid_sell_reseeds(run_id,symbol,cycle_number)
 WHERE status NOT IN ('DONE','CANCELLED','ABORTED');
