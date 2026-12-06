ALTER TABLE neutral_grid_orders
    ADD COLUMN pending_price numeric,
    ADD COLUMN pending_response_price numeric,
    ADD COLUMN response_price numeric,
    ADD COLUMN rejected_price numeric;
