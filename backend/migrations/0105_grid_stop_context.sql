-- Demo stop context only; financial plans and current commands unchanged.
ALTER TABLE grid_commands ADD COLUMN stop_request_targets jsonb;
ALTER TABLE grid_worker_heartbeat ADD COLUMN stop_context_worker_id text;
