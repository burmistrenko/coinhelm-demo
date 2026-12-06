-- Binance Demo / Bybit Demo only: durable original identity of one explicit downside-protection
-- SETTING save (ON/OFF + profit buffer; configuration only - never a native order, close, transfer or command).
--
-- Additive: a new metadata table only. No change to grid_run_symbols, grid_auto_margin_policy_requests (0107),
-- policies, financial plans, grid_commands or any existing row; no existing plan/opt-in migration.
-- Live/legacy saves never write here. The identity algorithm is shared with 0107 (grid_setting_policy_requests).
--
-- One row = one client request UUID of one user, bound immutably to the reviewed account, run, coin, cycle
-- generation, base downside revision, desired ON/OFF and the EXACT requested profit buffer (canonical decimal
-- text: no leading integer zeros, no trailing fraction zeros; unbounded, never rounded), with its disposition:
--   APPLIED  - the save committed in the SAME transaction; applied_revision = base_revision + 1 and
--              applied_profit_buffer_pct = the value actually persisted by the unchanged UPDATE (existing column
--              rules; may differ from the requested text, the proof then shows both).
--   REFUSED  - the admission refused it (nothing written to the setting); non-executable tombstone.
--   SEALED   - explicit user cancel of a never-admitted identity; non-executable tombstone.
-- A late copy of the same identity replays its row and can never be admitted again.
CREATE TABLE IF NOT EXISTS grid_downside_policy_requests (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    request_id uuid NOT NULL,
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES grid_runs(id) ON DELETE CASCADE,
    symbol text NOT NULL CHECK (symbol ~ '^[A-Z0-9]{3,30}$'),
    cycle_generation uuid NOT NULL,
    base_revision integer NOT NULL CHECK (base_revision >= 0),
    enabled boolean NOT NULL,
    profit_buffer_pct text NOT NULL CHECK (profit_buffer_pct ~ '^(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$'),
    disposition text NOT NULL CHECK (disposition IN ('APPLIED', 'REFUSED', 'SEALED')),
    applied_revision integer,
    applied_profit_buffer_pct numeric,
    detail text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, request_id),
    CONSTRAINT grid_downside_policy_requests_proof CHECK (
        (disposition = 'APPLIED' AND applied_revision = base_revision + 1
            AND applied_profit_buffer_pct IS NOT NULL AND detail IS NULL)
        OR (disposition <> 'APPLIED' AND applied_revision IS NULL AND applied_profit_buffer_pct IS NULL
            AND detail IS NOT NULL AND length(detail) > 0)
    )
);

CREATE INDEX IF NOT EXISTS grid_downside_policy_requests_account
    ON grid_downside_policy_requests (exchange_connection_id, symbol);
CREATE INDEX IF NOT EXISTS grid_downside_policy_requests_run
    ON grid_downside_policy_requests (run_id, symbol);

-- The binding and its proof are immutable once written (deletion only via the owning cascades).
CREATE OR REPLACE FUNCTION grid_downside_policy_requests_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'grid_downside_policy_requests rows are immutable';
END
$$;

DROP TRIGGER IF EXISTS grid_downside_policy_requests_no_update ON grid_downside_policy_requests;
CREATE TRIGGER grid_downside_policy_requests_no_update
    BEFORE UPDATE ON grid_downside_policy_requests
    FOR EACH ROW EXECUTE FUNCTION grid_downside_policy_requests_immutable();
