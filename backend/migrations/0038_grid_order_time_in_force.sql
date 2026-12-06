-- Persist the all-or-nothing policy in the same transaction as the close intent.
-- NULL on old protective closes means their original IOC policy.
ALTER TABLE grid_orders ADD COLUMN time_in_force text CHECK (time_in_force IN ('GTC','IOC','FOK','PostOnly'));
