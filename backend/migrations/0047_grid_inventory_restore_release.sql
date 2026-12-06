-- Explicitly journal budget returned for a user-confirmed inventory repair.
ALTER TABLE grid_budget_margin_rebalances
 DROP CONSTRAINT grid_budget_margin_rebalances_amount_usdt_check;
ALTER TABLE grid_budget_margin_rebalances ADD CONSTRAINT grid_budget_margin_rebalances_amount_usdt_check
 CHECK (amount_usdt >= 0 OR COALESCE(proof->>'kind' = 'INVENTORY_RESTORE_RELEASE',false));
