CREATE TABLE grid_extra_buy_batches (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES grid_runs(id),
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    cycle_generation uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('QUOTED','PREPARED','MARGIN_SUBMITTING','MARGIN_ACCEPTED','READY','ORDERS_SUBMITTING','UNCERTAIN','DONE','ABORTED')),
    quote jsonb NOT NULL,
    message text NOT NULL DEFAULT '',
    margin_sent_ms bigint,
    margin_confirmed boolean NOT NULL DEFAULT false,
    margin_response jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX grid_extra_buy_pending ON grid_extra_buy_batches(run_id,symbol) WHERE status NOT IN ('QUOTED','DONE','ABORTED');
ALTER TABLE grid_orders ADD COLUMN extra_buy_batch_id uuid REFERENCES grid_extra_buy_batches(id);
ALTER TABLE grid_run_symbols ADD COLUMN extra_buy_capital jsonb;
ALTER TABLE grid_run_symbols ADD COLUMN extra_buy_pending_id uuid REFERENCES grid_extra_buy_batches(id);
