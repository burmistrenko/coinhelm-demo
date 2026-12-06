ALTER TABLE exchange_connections
    ADD COLUMN margin_mode text
        CHECK (margin_mode IN ('ISOLATED_MARGIN', 'REGULAR_MARGIN', 'PORTFOLIO_MARGIN'));

ALTER TABLE grid_commands
    ADD COLUMN margin_mode text
        CHECK (margin_mode IN ('ISOLATED_MARGIN', 'REGULAR_MARGIN'));

CREATE UNIQUE INDEX grid_commands_pending_margin_mode_unique
    ON grid_commands (exchange_connection_id)
    WHERE command = 'SET_MARGIN_MODE'
      AND status IN ('PENDING', 'PROCESSING');
