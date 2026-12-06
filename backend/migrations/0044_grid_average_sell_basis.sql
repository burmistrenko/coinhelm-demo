-- Explicit per-cycle opt-in: preserve every existing and newly admitted policy
-- until the owner enables true average-basis pricing for that cycle.
ALTER TABLE grid_run_symbols ADD COLUMN average_sell_basis_enabled boolean NOT NULL DEFAULT false;
