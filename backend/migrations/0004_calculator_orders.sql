CREATE TABLE calculator_orders (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    exchange text NOT NULL,
    trading_mode text NOT NULL CHECK (trading_mode IN ('DEMO', 'LIVE')),
    symbol text NOT NULL,
    direction text NOT NULL CHECK (direction IN ('LONG', 'SHORT')),
    order_kind text NOT NULL CHECK (order_kind IN ('MARKET', 'LIMIT')),
    order_link_id text NOT NULL UNIQUE,
    exchange_order_id text,
    status text NOT NULL CHECK (status IN ('SUBMITTING', 'SUBMITTED', 'NEEDS_ATTENTION')),
    input_payload jsonb NOT NULL,
    quote_payload jsonb NOT NULL,
    error_text text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX calculator_orders_user_created_idx
    ON calculator_orders (user_id, created_at DESC);

CREATE INDEX calculator_orders_user_symbol_idx
    ON calculator_orders (user_id, symbol, created_at DESC);
