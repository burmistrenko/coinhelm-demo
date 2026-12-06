ALTER TABLE calculator_orders
    DROP CONSTRAINT calculator_orders_status_check;

ALTER TABLE calculator_orders
    ADD CONSTRAINT calculator_orders_status_check CHECK (
        status IN (
            'SUBMITTING', 'SUBMITTED', 'ENTRY_OPEN', 'ACTIVE',
            'COMPLETED_TP', 'COMPLETED_SL', 'CLOSED_EXTERNALLY',
            'ENTRY_CANCELLED', 'NEEDS_ATTENTION'
        )
    ),
    ADD COLUMN take_profit_order_link_id text UNIQUE,
    ADD COLUMN take_profit_exchange_order_id text,
    ADD COLUMN take_profit_quantity numeric(30, 12),
    ADD COLUMN take_profit_status text,
    ADD COLUMN take_profit_revision integer NOT NULL DEFAULT 0,
    ADD COLUMN filled_quantity numeric(30, 12) NOT NULL DEFAULT 0,
    ADD COLUMN completed_at timestamptz;

CREATE INDEX calculator_orders_worker_idx
    ON calculator_orders (status, updated_at)
    WHERE status IN ('ENTRY_OPEN', 'ACTIVE');
