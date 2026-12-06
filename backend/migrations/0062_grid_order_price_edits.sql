ALTER TABLE grid_orders ADD COLUMN manual_price boolean NOT NULL DEFAULT false;
CREATE TABLE grid_order_price_edits (
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES grid_runs(id), symbol text NOT NULL,
 cycle_number integer NOT NULL, cycle_generation uuid NOT NULL,
 order_id uuid REFERENCES grid_orders(id), pair_id uuid REFERENCES grid_lifebuoys(id),
 native_order_id text NOT NULL, order_link_id text NOT NULL, side text NOT NULL,
 old_price numeric NOT NULL, new_price numeric NOT NULL, quantity numeric NOT NULL,
 status text NOT NULL, proof jsonb NOT NULL, message text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_order_price_edit_pending ON grid_order_price_edits(run_id,symbol)
 WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN');
