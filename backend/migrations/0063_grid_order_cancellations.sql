ALTER TABLE grid_orders ADD COLUMN manual_cancelled boolean NOT NULL DEFAULT false;
CREATE TABLE grid_order_cancellations (
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES grid_runs(id), symbol text NOT NULL,
 cycle_number integer NOT NULL, cycle_generation uuid NOT NULL,
 order_id uuid REFERENCES grid_orders(id), pair_id uuid REFERENCES grid_lifebuoys(id),
 native_order_id text NOT NULL, order_link_id text NOT NULL, side text NOT NULL,
 price numeric NOT NULL, quantity numeric NOT NULL,
 status text NOT NULL, proof jsonb NOT NULL DEFAULT '{}', message text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_order_cancellation_pending ON grid_order_cancellations(run_id,symbol)
 WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN');
