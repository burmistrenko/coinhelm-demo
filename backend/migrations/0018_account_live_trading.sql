ALTER TABLE exchange_connections
    ADD COLUMN live_trading_enabled boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT exchange_connections_live_trading_mode_check CHECK (
        trading_mode = 'LIVE' OR live_trading_enabled = false
    );
