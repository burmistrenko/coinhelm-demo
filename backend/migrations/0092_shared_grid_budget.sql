-- Old cycles keep their frozen sizing and allocation; new plans opt in explicitly.
ALTER TABLE grid_run_symbols ADD COLUMN budget_allocation_policy text NOT NULL DEFAULT 'LEGACY';
ALTER TABLE grid_run_symbols ADD CONSTRAINT grid_budget_allocation_policy_known CHECK (budget_allocation_policy IN ('LEGACY','BALANCED_SIDES_V1'));
