ALTER TABLE grid_run_symbols ADD COLUMN buy_paused boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN buy_pause_state text NOT NULL DEFAULT 'ACTIVE'
    CHECK (buy_pause_state IN ('ACTIVE', 'PAUSING', 'PAUSED'));
ALTER TABLE grid_run_symbols ADD COLUMN buy_pause_error text;
ALTER TABLE grid_run_symbols ADD COLUMN buy_pause_command_id bigint REFERENCES grid_commands(id);
ALTER TABLE grid_orders ADD COLUMN pause_replaces_id uuid REFERENCES grid_orders(id);
CREATE UNIQUE INDEX grid_orders_pause_replacement ON grid_orders(pause_replaces_id)
    WHERE pause_replaces_id IS NOT NULL;
ALTER TABLE grid_orders ADD COLUMN executed_quantity numeric;
