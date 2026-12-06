ALTER TABLE grid_run_symbols ADD COLUMN reserve_first jsonb;
CREATE TABLE grid_startup_reserves (
 scope_key text PRIMARY KEY,
 user_id uuid NOT NULL REFERENCES users(id),
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id),
 symbol text NOT NULL,
 status text NOT NULL CHECK(status IN ('SUBMITTING','ACCEPTED','UNCERTAIN','REJECTED','CONFIRMED')),
 amount_usdt numeric NOT NULL CHECK(amount_usdt>0),
 facts jsonb NOT NULL, error_text text,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_startup_reserve_pending ON grid_startup_reserves(exchange_connection_id)
 WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN');
