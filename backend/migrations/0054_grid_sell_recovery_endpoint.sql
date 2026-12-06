-- Keep immutable cancelled attempts, but only one current owner per BUY slice.
DROP INDEX grid_partial_sell_endpoint;
CREATE UNIQUE INDEX grid_partial_sell_endpoint ON grid_orders(paired_order_id,source_fill_quantity)
    WHERE source_fill_quantity IS NOT NULL AND status<>'POST_ONLY_REPLACED';
