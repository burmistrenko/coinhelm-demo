-- A working revision inside the original cycle; never a synthetic ENTRY.
CREATE TABLE grid_restorations (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES grid_runs(id),
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    cycle_generation uuid NOT NULL,
    status text NOT NULL,
    config jsonb NOT NULL,
    proof jsonb NOT NULL DEFAULT '{}',
    events jsonb NOT NULL DEFAULT '[]',
    message text NOT NULL DEFAULT '',
    margin_sent_ms bigint,
    margin_response jsonb,
    margin_confirmed boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (run_id,symbol) REFERENCES grid_run_symbols(run_id,symbol)
);
CREATE UNIQUE INDEX grid_restoration_busy ON grid_restorations(run_id,symbol)
    WHERE status IN ('CANCELLING','MARGIN_SUBMITTING','MARGIN_ACCEPTED','RESTORING','UNCERTAIN');
ALTER TABLE grid_orders ADD COLUMN trading_retired boolean NOT NULL DEFAULT false;
ALTER TABLE grid_orders ADD COLUMN restoration_id uuid REFERENCES grid_restorations(id);
ALTER TABLE grid_run_symbols ADD COLUMN restoration_state jsonb;
