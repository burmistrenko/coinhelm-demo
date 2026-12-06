ALTER TABLE exchange_connections
    ADD COLUMN theme text NOT NULL DEFAULT 'crypto-man'
    CHECK (theme IN ('crypto-man', 'crypto-girl'));
