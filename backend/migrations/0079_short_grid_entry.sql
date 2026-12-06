-- The signed Grid order journal also records the directional startup entry.
ALTER TABLE neutral_grid_orders DROP CONSTRAINT neutral_grid_orders_kind_check;
ALTER TABLE neutral_grid_orders ADD CONSTRAINT neutral_grid_orders_kind_check
    CHECK (kind IN ('CELL', 'CLOSE', 'ENTRY'));
CREATE UNIQUE INDEX neutral_grid_single_entry ON neutral_grid_orders(run_id) WHERE kind='ENTRY';
