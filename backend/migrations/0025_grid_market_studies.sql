-- Calculations are separate from trading sessions and completed trades.
CREATE TABLE grid_market_studies (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
    symbol text NOT NULL,
    method_version text NOT NULL,
    inputs jsonb NOT NULL,
    result jsonb NOT NULL,
    candles jsonb NOT NULL,
    saved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX grid_market_studies_saved_history
ON grid_market_studies (user_id, exchange_connection_id, saved_at DESC, id)
WHERE saved_at IS NOT NULL;
