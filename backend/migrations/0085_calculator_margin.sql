CREATE TABLE calculator_margin_transfers (
 id bigserial PRIMARY KEY,
 user_id uuid NOT NULL REFERENCES users(id),
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id),
 calculator_order_id uuid NOT NULL REFERENCES calculator_orders(id),
 request_id uuid NOT NULL,
 amount_usdt numeric NOT NULL CHECK(amount_usdt>0),
 status text NOT NULL CHECK(status IN ('SUBMITTING','ACCEPTED','UNCERTAIN','REJECTED','CONFIRMED')),
 facts jsonb NOT NULL,
 error_text text,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(user_id,exchange_connection_id,request_id)
);
CREATE UNIQUE INDEX calculator_margin_pending ON calculator_margin_transfers(exchange_connection_id)
 WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN');
