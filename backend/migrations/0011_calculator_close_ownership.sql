ALTER TABLE calculator_orders
    ADD COLUMN final_close_order_id text;

UPDATE calculator_orders
SET final_close_order_id = take_profit_exchange_order_id
WHERE status = 'COMPLETED_TP'
  AND take_profit_exchange_order_id IS NOT NULL;

CREATE INDEX calculator_orders_final_close_order_idx
    ON calculator_orders (exchange_connection_id, final_close_order_id)
    WHERE final_close_order_id IS NOT NULL;
