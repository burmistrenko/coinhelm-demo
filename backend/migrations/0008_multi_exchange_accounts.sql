ALTER TABLE exchange_connections
    ADD COLUMN id uuid,
    ADD COLUMN title text;

UPDATE exchange_connections
SET id = user_id,
    title = CASE
        WHEN trading_mode = 'DEMO' THEN 'Bybit Demo'
        ELSE 'Bybit Live'
    END;

ALTER TABLE exchange_connections
    ALTER COLUMN id SET NOT NULL,
    ALTER COLUMN title SET NOT NULL,
    DROP CONSTRAINT exchange_connections_pkey,
    ADD CONSTRAINT exchange_connections_pkey PRIMARY KEY (id),
    ADD CONSTRAINT exchange_connections_title_not_blank CHECK (length(btrim(title)) > 0);

CREATE UNIQUE INDEX exchange_connections_user_title_unique
    ON exchange_connections (user_id, lower(title));

CREATE INDEX exchange_connections_user_created_idx
    ON exchange_connections (user_id, created_at);

CREATE TABLE module_exchange_accounts (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    module text NOT NULL CHECK (module IN ('GRID', 'CALCULATOR')),
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, module),
    UNIQUE (exchange_connection_id)
);

ALTER TABLE grid_runs
    ADD COLUMN exchange_connection_id uuid REFERENCES exchange_connections(id) ON DELETE RESTRICT;

UPDATE grid_runs AS run
SET exchange_connection_id = connection.id
FROM exchange_connections AS connection
WHERE connection.user_id = run.user_id;

INSERT INTO module_exchange_accounts (user_id, module, exchange_connection_id)
SELECT DISTINCT ON (run.user_id)
       run.user_id, 'GRID', run.exchange_connection_id
FROM grid_runs AS run
WHERE run.status IN ('STARTING', 'RUNNING', 'STOPPING')
  AND run.exchange_connection_id IS NOT NULL
ORDER BY run.user_id, run.started_at DESC;

ALTER TABLE calculator_orders
    ADD COLUMN exchange_connection_id uuid REFERENCES exchange_connections(id) ON DELETE RESTRICT;

UPDATE calculator_orders AS order_row
SET exchange_connection_id = connection.id
FROM exchange_connections AS connection
WHERE connection.user_id = order_row.user_id;
