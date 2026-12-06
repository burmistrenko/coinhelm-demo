-- Opt-in: do not change any existing Grid's trading permissions.
ALTER TABLE grid_configs ADD COLUMN buy_streak_limit integer CHECK (buy_streak_limit > 0);
ALTER TABLE grid_account_configs ADD COLUMN buy_streak_limit integer CHECK (buy_streak_limit > 0);
ALTER TABLE grid_run_symbols ADD COLUMN buy_streak_limit integer CHECK (buy_streak_limit > 0);
ALTER TABLE grid_run_symbols ADD COLUMN buy_streak_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE grid_run_symbols ADD COLUMN buy_streak_state jsonb;
ALTER TABLE grid_run_symbols DROP CONSTRAINT grid_run_symbols_buy_pause_origin_check;
ALTER TABLE grid_run_symbols ADD CONSTRAINT grid_run_symbols_buy_pause_origin_check
 CHECK (buy_pause_origin IN ('NONE','MANUAL','AUTO','STREAK'));
CREATE TABLE grid_buy_streak_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 run_id uuid NOT NULL, symbol text NOT NULL, cycle_generation uuid NOT NULL,
 event_type text NOT NULL, proof jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY (run_id,symbol) REFERENCES grid_run_symbols(run_id,symbol)
);
