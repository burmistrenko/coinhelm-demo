-- LONG orders get the same «proof» field as SHORT/Neutral orders,
-- so a waiting order carries its waiting reason (proof.waitingReason). Nullable, no data change.
ALTER TABLE grid_orders ADD COLUMN IF NOT EXISTS proof jsonb;
