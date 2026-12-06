-- Completed report facts are durable; reading a page never reconciles native APIs.
CREATE TABLE completed_economic_snapshots (
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
 kind text NOT NULL CHECK(kind IN ('LONG','SIGNED','CALCULATOR')),
 entity_id uuid NOT NULL, symbol text NOT NULL, cycle_number integer NOT NULL,
 source_hash text NOT NULL, verified_source_hash text,
 payload jsonb NOT NULL DEFAULT '{}', prior_versions jsonb NOT NULL DEFAULT '[]', ready boolean NOT NULL DEFAULT false,
 completed_at timestamptz, attempted_at timestamptz, verified_at timestamptz,
 next_retry_at timestamptz NOT NULL DEFAULT now(), last_error text,
 PRIMARY KEY(exchange_connection_id,kind,entity_id,symbol,cycle_number)
);
CREATE INDEX completed_economics_pending ON completed_economic_snapshots(next_retry_at,completed_at DESC) WHERE NOT ready;

CREATE TABLE exchange_closed_trade_archive (
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
 symbol text NOT NULL, order_id text NOT NULL, closed_at_ms bigint NOT NULL,
 cash_hash text NOT NULL, raw_receipt jsonb NOT NULL, payload jsonb NOT NULL,
 verified_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(exchange_connection_id,symbol,order_id)
);
CREATE INDEX exchange_closed_trade_time ON exchange_closed_trade_archive(exchange_connection_id,closed_at_ms DESC);
CREATE TABLE exchange_history_sync (
 exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
 symbol text NOT NULL, requested_ms bigint NOT NULL DEFAULT 0, verified_ms bigint NOT NULL DEFAULT -1,
 initialized boolean NOT NULL DEFAULT false, synced_at timestamptz,
 next_retry_at timestamptz NOT NULL DEFAULT now(), last_error text,
 PRIMARY KEY(exchange_connection_id,symbol)
);
