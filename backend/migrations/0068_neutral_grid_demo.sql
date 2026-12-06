-- Separate lifecycle: ordinary LONG Grid accounting must never adopt signed Neutral inventory.
CREATE TABLE neutral_grid_quotes (
 id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id),
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id),
 plan jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE neutral_grid_runs (
 id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id),
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id),
 symbol text NOT NULL, status text NOT NULL CHECK(status IN ('STARTING','RUNNING','STOPPING','STOPPED','ERROR')),
 plan jsonb NOT NULL, snapshot jsonb NOT NULL DEFAULT '{}', error_text text,
 setup_phase text NOT NULL DEFAULT 'PLANNED', created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX neutral_grid_account_owner ON neutral_grid_runs(exchange_connection_id) WHERE status<>'STOPPED';
CREATE TABLE neutral_grid_orders (
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES neutral_grid_runs(id),
 interval_index integer, leg integer NOT NULL, attempt integer NOT NULL DEFAULT 0,
 kind text NOT NULL CHECK(kind IN ('CELL','CLOSE')), side text NOT NULL CHECK(side IN ('Buy','Sell')),
 price numeric, quantity numeric NOT NULL CHECK(quantity>0), executed_quantity numeric NOT NULL DEFAULT 0,
 avg_price numeric, order_link_id text NOT NULL UNIQUE, exchange_order_id text,
 status text NOT NULL, parent_id uuid UNIQUE REFERENCES neutral_grid_orders(id), cancel_sent boolean NOT NULL DEFAULT false,
 proof jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,interval_index,leg,attempt)
);
CREATE TABLE neutral_grid_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run_id uuid NOT NULL REFERENCES neutral_grid_runs(id),
 event_type text NOT NULL, proof jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
-- Claim the entire demo account. Both existing strategy senders journal before native writes.
CREATE FUNCTION neutral_grid_account_fence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE account uuid;
BEGIN
 IF TG_TABLE_NAME='grid_run_symbols' THEN
   SELECT exchange_connection_id INTO account FROM grid_runs WHERE id=NEW.run_id;
 ELSE account=NEW.exchange_connection_id;
 END IF;
 IF account IS NOT NULL AND EXISTS(SELECT 1 FROM exchange_connections WHERE id=account AND exchange='BYBIT' AND trading_mode='DEMO') THEN
   PERFORM pg_advisory_xact_lock(hashtext(account::text));
   IF EXISTS(SELECT 1 FROM neutral_grid_runs WHERE exchange_connection_id=account AND status<>'STOPPED') THEN
     RAISE EXCEPTION 'The account is used by a Neutral Demo Grid. Stop it first.';
   END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER neutral_grid_regular_fence BEFORE INSERT ON grid_run_symbols FOR EACH ROW EXECUTE FUNCTION neutral_grid_account_fence();
CREATE TRIGGER neutral_grid_calculator_fence BEFORE INSERT ON calculator_orders FOR EACH ROW EXECUTE FUNCTION neutral_grid_account_fence();

CREATE FUNCTION neutral_grid_account_identity_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.exchange IS DISTINCT FROM OLD.exchange OR NEW.trading_mode IS DISTINCT FROM OLD.trading_mode
     OR NEW.api_key_ciphertext IS DISTINCT FROM OLD.api_key_ciphertext OR NEW.api_secret_ciphertext IS DISTINCT FROM OLD.api_secret_ciphertext)
    AND EXISTS(SELECT 1 FROM neutral_grid_runs WHERE exchange_connection_id=OLD.id AND status<>'STOPPED') THEN
   RAISE EXCEPTION 'Stop the Neutral Grid before changing keys or the account mode.';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER neutral_grid_account_identity_fence BEFORE UPDATE ON exchange_connections
 FOR EACH ROW EXECUTE FUNCTION neutral_grid_account_identity_fence();
