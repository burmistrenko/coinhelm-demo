ALTER TABLE calculator_orders
    DROP CONSTRAINT calculator_orders_status_check;

ALTER TABLE calculator_orders
    ADD CONSTRAINT calculator_orders_status_check CHECK (
        status IN (
            'SUBMITTING', 'SUBMITTED', 'ENTRY_OPEN', 'ACTIVE',
            'CLOSING_MANUAL', 'COMPLETED_MANUAL',
            'COMPLETED_TP', 'COMPLETED_SL', 'CLOSED_EXTERNALLY',
            'ENTRY_CANCELLED', 'NEEDS_ATTENTION'
        )
    ),
    ADD COLUMN manual_close_order_link_id text UNIQUE,
    ADD COLUMN manual_close_exchange_order_id text,
    ADD COLUMN manual_close_requested_at timestamptz;

DROP INDEX calculator_orders_worker_idx;

CREATE INDEX calculator_orders_worker_idx
    ON calculator_orders (status, updated_at)
    WHERE status IN ('ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL');

ALTER TABLE grid_commands
    ADD COLUMN calculator_order_id uuid REFERENCES calculator_orders(id) ON DELETE RESTRICT;

CREATE INDEX grid_commands_calculator_order_idx
    ON grid_commands (calculator_order_id, status)
    WHERE calculator_order_id IS NOT NULL;
