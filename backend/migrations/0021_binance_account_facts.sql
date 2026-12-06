CREATE TABLE binance_account_preflight (
    exchange_connection_id uuid PRIMARY KEY REFERENCES exchange_connections(id) ON DELETE CASCADE,
    facts jsonb NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE binance_executions (
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
    symbol text NOT NULL,
    trade_id bigint NOT NULL,
    order_id bigint NOT NULL,
    commission numeric NOT NULL,
    commission_asset text NOT NULL,
    realized_pnl numeric NOT NULL,
    quantity numeric NOT NULL,
    price numeric NOT NULL,
    quote_quantity numeric NOT NULL,
    is_maker boolean NOT NULL,
    side text NOT NULL,
    position_side text NOT NULL,
    execution_time_ms bigint NOT NULL,
    PRIMARY KEY (exchange_connection_id, symbol, trade_id)
);
