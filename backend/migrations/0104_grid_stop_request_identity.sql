-- Demo STOP_ALL transport identity only; no trading parameters or existing commands change.
ALTER TABLE grid_commands ADD COLUMN stop_request_id uuid;
CREATE UNIQUE INDEX grid_stop_request_identity
 ON grid_commands(user_id,exchange_connection_id,stop_request_id)
 WHERE stop_request_id IS NOT NULL;
