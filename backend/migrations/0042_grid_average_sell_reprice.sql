-- Preserve working Live cycles; new/re-added cycles use symmetric repricing.
ALTER TABLE grid_run_symbols ADD COLUMN average_sell_reprice_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ALTER COLUMN average_sell_reprice_enabled SET DEFAULT true;
