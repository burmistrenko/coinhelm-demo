-- Optional identity for the Demo cycle-policy recovery path. Existing commands
-- and the legacy Live path are unchanged.
ALTER TABLE grid_commands ADD COLUMN cycle_request_id uuid;
ALTER TABLE grid_commands ADD COLUMN cycle_request_payload jsonb;
CREATE UNIQUE INDEX grid_cycle_request_identity
    ON grid_commands(user_id, exchange_connection_id, cycle_request_id)
    WHERE cycle_request_id IS NOT NULL;
