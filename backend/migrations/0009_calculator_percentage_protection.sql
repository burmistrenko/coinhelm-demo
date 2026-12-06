ALTER TABLE calculator_orders
    ADD COLUMN active_entry_price numeric(30, 12),
    ADD COLUMN active_stop_loss_price numeric(30, 12),
    ADD COLUMN take_profit_price numeric(30, 12);
