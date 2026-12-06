CREATE TABLE position_partial_closes (
 id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id),
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id),
 symbol text NOT NULL, side text NOT NULL CHECK(side IN ('Buy','Sell')),
 owner_kind text NOT NULL, owner_id uuid, owner_revision text,
 order_type text NOT NULL CHECK(order_type IN ('Market','Limit')),
 quantity numeric NOT NULL CHECK(quantity>0), price numeric,
 order_link_id text NOT NULL UNIQUE, exchange_order_id text,
 status text NOT NULL, cancel_sent boolean NOT NULL DEFAULT false,
 executed_quantity numeric NOT NULL DEFAULT 0,
 proof jsonb NOT NULL, message text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(executed_quantity>=0 AND executed_quantity<=quantity),
 CHECK((order_type='Limit' AND price>0) OR (order_type='Market' AND price IS NULL))
);
CREATE UNIQUE INDEX position_partial_close_active ON position_partial_closes(exchange_connection_id,symbol)
 WHERE status IN ('PREPARING','SUBMITTING','UNCERTAIN','OPEN','CANCELLING');
ALTER TABLE grid_orders DROP CONSTRAINT grid_orders_role_check;
ALTER TABLE grid_orders ADD CONSTRAINT grid_orders_role_check
 CHECK(role IN ('ENTRY','CELL_BUY','CELL_SELL','FINAL_CLOSE','PARTIAL_CLOSE'));
ALTER TABLE neutral_grid_orders DROP CONSTRAINT neutral_grid_orders_kind_check;
ALTER TABLE neutral_grid_orders ADD CONSTRAINT neutral_grid_orders_kind_check
 CHECK(kind IN ('CELL','CLOSE','ENTRY','TP','PARTIAL_CLOSE'));
