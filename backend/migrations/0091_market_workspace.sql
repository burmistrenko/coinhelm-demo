-- Market display preferences are private to a user and exchange account.
CREATE TABLE market_workspaces (
    user_id uuid NOT NULL,
    exchange_connection_id uuid NOT NULL,
    settings jsonb NOT NULL,
    PRIMARY KEY (user_id, exchange_connection_id),
    FOREIGN KEY (user_id, exchange_connection_id)
        REFERENCES exchange_connections(user_id, id) ON DELETE CASCADE
);
CREATE TABLE market_workspace_symbols (
    user_id uuid NOT NULL,
    exchange_connection_id uuid NOT NULL,
    symbol text NOT NULL,
    PRIMARY KEY (user_id, exchange_connection_id, symbol),
    FOREIGN KEY (user_id, exchange_connection_id)
        REFERENCES exchange_connections(user_id, id) ON DELETE CASCADE
);
