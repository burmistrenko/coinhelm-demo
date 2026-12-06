CREATE TABLE historical_market_candles (
    exchange text NOT NULL, market_environment text NOT NULL,
    symbol text NOT NULL, interval text NOT NULL, open_time bigint NOT NULL,
    close_time bigint NOT NULL, open numeric NOT NULL, high numeric NOT NULL,
    low numeric NOT NULL, close numeric NOT NULL, volume numeric NOT NULL,
    fetched_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(exchange, market_environment, symbol, interval, open_time),
    CHECK (close_time >= open_time AND open > 0 AND low > 0 AND high >= low AND close > 0 AND volume >= 0)
);
CREATE TABLE grid_opportunity_reports (
    id uuid PRIMARY KEY, user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'QUEUED', inputs jsonb NOT NULL,
    progress jsonb NOT NULL DEFAULT '{}'::jsonb, result jsonb,
    error text, created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
);
CREATE INDEX grid_opportunity_reports_user_history ON grid_opportunity_reports(user_id,created_at DESC);
CREATE TABLE market_download_budgets (
    endpoint text PRIMARY KEY, window_start bigint NOT NULL DEFAULT 0,
    used_weight integer NOT NULL DEFAULT 0, next_read_at double precision NOT NULL DEFAULT 0,
    paused_until double precision NOT NULL DEFAULT 0
);
