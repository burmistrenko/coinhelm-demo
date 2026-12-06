-- Existing cycles keep their frozen inventory; reserve belongs to newly admitted plans.
ALTER TABLE grid_run_symbols ADD COLUMN initial_tp_reserve_quantity numeric(38,18) NOT NULL DEFAULT 0
    CHECK (initial_tp_reserve_quantity >= 0);
