ALTER TABLE grid_run_symbols ADD COLUMN partial_buy_sells_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ALTER COLUMN partial_buy_sells_enabled SET DEFAULT true;
ALTER TABLE grid_orders ADD COLUMN source_fill_quantity numeric;
ALTER TABLE grid_orders ADD COLUMN cell_min_net_usdt numeric;
ALTER TABLE grid_orders ADD CONSTRAINT grid_partial_sell_slice CHECK (
    source_fill_quantity IS NULL OR
    (role='CELL_SELL' AND paired_order_id IS NOT NULL AND source_fill_quantity>0
     AND cell_min_net_usdt IS NOT NULL AND cell_min_net_usdt>=0));
CREATE UNIQUE INDEX grid_partial_sell_endpoint ON grid_orders(paired_order_id,source_fill_quantity)
    WHERE source_fill_quantity IS NOT NULL;
