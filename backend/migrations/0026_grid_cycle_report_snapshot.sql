ALTER TABLE grid_completed_cycles
    ADD COLUMN plan_snapshot jsonb,
    ADD COLUMN levels_snapshot jsonb;

-- The mutable symbol plan and levels are replaced when a new cycle starts.
-- Existing archived cycles cannot be reconstructed safely from the new plan.
