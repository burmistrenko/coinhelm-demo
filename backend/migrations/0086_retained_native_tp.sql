ALTER TABLE neutral_grid_orders DROP CONSTRAINT neutral_grid_orders_kind_check;
ALTER TABLE neutral_grid_orders ADD CONSTRAINT neutral_grid_orders_kind_check CHECK(kind IN ('CELL','CLOSE','ENTRY','TP'));
ALTER TABLE neutral_grid_runs ADD COLUMN retained_tp_mode text NOT NULL DEFAULT 'SOFTWARE' CHECK(retained_tp_mode IN ('SOFTWARE','PENDING','NATIVE','NATIVE_ERROR'));
ALTER TABLE neutral_grid_runs ADD COLUMN retained_tp_order_id uuid REFERENCES neutral_grid_orders(id);
CREATE TABLE neutral_grid_tp_edits (
 id uuid PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES neutral_grid_runs(id),
 order_id uuid REFERENCES neutral_grid_orders(id),
 status text NOT NULL CHECK(status IN ('QUOTED','SUBMITTING','ACCEPTED','UNCERTAIN','DONE','REJECTED')),
 price numeric NOT NULL CHECK(price>0),
 quantity numeric NOT NULL CHECK(quantity>0),
 proof jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX neutral_tp_pending_edit ON neutral_grid_tp_edits(run_id) WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN');
CREATE UNIQUE INDEX neutral_tp_one_working_order ON neutral_grid_orders(run_id) WHERE kind='TP' AND status NOT IN ('FILLED','CANCELLED','REJECTED');
