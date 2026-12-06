ALTER TABLE grid_commands
    ADD COLUMN exchange_connection_id uuid REFERENCES exchange_connections(id) ON DELETE RESTRICT,
    ADD COLUMN exchange_order_id text;

CREATE INDEX grid_commands_exchange_order_idx
    ON grid_commands (exchange_connection_id, exchange_order_id)
    WHERE exchange_order_id IS NOT NULL;
