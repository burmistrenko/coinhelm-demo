CREATE TABLE grid_lifebuoys (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES grid_runs(id),
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    cycle_generation uuid NOT NULL,
    batch_id uuid NOT NULL REFERENCES grid_extra_buy_batches(id),
    status text NOT NULL DEFAULT 'QUOTED',
    message text NOT NULL DEFAULT '',
    config jsonb NOT NULL,
    base_quantity numeric NOT NULL CHECK (base_quantity > 0),
    rounds jsonb NOT NULL DEFAULT '[]',
    sell_link_id text,
    sell_order_id text,
    sell_quantity numeric,
    sell_price numeric,
    sell_sent_ms bigint,
    stop_requested boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_lifebuoy_active ON grid_lifebuoys(run_id,symbol)
    WHERE status NOT IN ('QUOTED','DONE','STOPPED');
CREATE UNIQUE INDEX grid_lifebuoy_sell_identity ON grid_lifebuoys(sell_link_id)
    WHERE sell_link_id IS NOT NULL;
ALTER TABLE grid_run_symbols ADD COLUMN lifebuoy_id uuid REFERENCES grid_lifebuoys(id);
