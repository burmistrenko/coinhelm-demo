-- Binance Demo / Bybit Demo only: durable original identity of one explicit ordinary LONG Grid
-- automation SETTING save (shift / extra_sell switch; configuration only - never a native order, amendment,
-- cancellation, command or price move).
--
-- Additive: a new metadata table only. No change to grid_run_symbols, grid_automation_changes, grid_orders,
-- grid_auto_margin_policy_requests (0107), grid_downside_policy_requests (0108),
-- grid_buy_streak_policy_requests (0109), financial plans, grid_commands or any existing row; no existing
-- plan/opt-in migration. Live/legacy saves never write here. The identity algorithm is shared with 0107-0109
-- (grid_setting_policy_requests).
--
-- One row = one client request UUID of one user, bound immutably to the reviewed account, run, coin, cycle
-- generation, base automation revision, the control ('shift' | 'extra_sell') and the desired strict boolean,
-- with its disposition:
--   APPLIED  - the unchanged save committed in the SAME transaction; applied_revision = base_revision + 1 and
--              applied_controls = the complete controls map actually persisted by the unchanged UPDATE (a JSON
--              object whose 'shift' and 'extra_sell' are booleans and whose bound control equals `enabled`).
--   REFUSED  - the 233 run/coin admission, the SOURCE_PAIRS shift guard, the in-flight pencil guard or the
--              generation/revision check refused it BEFORE any write; non-executable tombstone.
--   SEALED   - explicit user cancel of a never-admitted identity; non-executable tombstone.
-- The transient pre-write "bot is busy" refusal (run advisory lock timeout) is NEVER stored here: its
-- transaction rolls back completely, so the same identity can still be admitted once later.
-- A late copy of a stored identity replays its row and can never be admitted again.
-- Revisions are bigint so that any accepted non-negative request revision can be stored (storage range only).
CREATE TABLE IF NOT EXISTS grid_automation_policy_requests (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    request_id uuid NOT NULL,
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES grid_runs(id) ON DELETE CASCADE,
    symbol text NOT NULL CHECK (symbol ~ '^[A-Z0-9]{3,30}$'),
    cycle_generation uuid NOT NULL,
    base_revision bigint NOT NULL CHECK (base_revision >= 0),
    control text NOT NULL CHECK (control IN ('shift', 'extra_sell')),
    enabled boolean NOT NULL,
    disposition text NOT NULL CHECK (disposition IN ('APPLIED', 'REFUSED', 'SEALED')),
    applied_revision bigint,
    applied_controls jsonb,
    detail text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, request_id),
    -- NULL-safe proof: a SQL CHECK accepts UNKNOWN, so every comparison that can see a NULL (missing JSON key,
    -- NULL applied_revision/applied_controls/detail) is forced to a definite boolean with IS TRUE, and the whole
    -- expression is additionally COALESCEd to false. A missing 'shift' / 'extra_sell' key, a JSON null, a
    -- non-boolean value, a bound control that differs from `enabled`, or a NULL applied_revision is therefore
    -- a CheckViolation, never an accepted UNKNOWN. Additional boolean-or-other keys in the controls object are
    -- neither required nor rejected (unchanged policy). applied_revision is checked as
    -- "applied_revision > base_revision AND applied_revision - 1 = base_revision" (equivalent to
    -- base_revision + 1) so a base_revision at the bigint maximum cannot raise a numeric overflow instead of a
    -- CheckViolation; applied_revision - 1 cannot underflow because applied_revision > base_revision >= 0.
    CONSTRAINT grid_automation_policy_requests_proof CHECK (
        COALESCE(
            (disposition = 'APPLIED'
                AND applied_revision IS NOT NULL
                AND (applied_revision > base_revision) IS TRUE
                AND (applied_revision - 1 = base_revision) IS TRUE
                AND detail IS NULL
                AND applied_controls IS NOT NULL
                AND (jsonb_typeof(applied_controls) = 'object') IS TRUE
                AND (applied_controls -> 'shift') IS NOT NULL
                AND (applied_controls -> 'extra_sell') IS NOT NULL
                AND (jsonb_typeof(applied_controls -> 'shift') = 'boolean') IS TRUE
                AND (jsonb_typeof(applied_controls -> 'extra_sell') = 'boolean') IS TRUE
                AND ((applied_controls -> control) = to_jsonb(enabled)) IS TRUE)
            OR (disposition <> 'APPLIED'
                AND applied_revision IS NULL
                AND applied_controls IS NULL
                AND detail IS NOT NULL
                AND (length(detail) > 0) IS TRUE),
            false
        )
    )
);

CREATE INDEX IF NOT EXISTS grid_automation_policy_requests_account
    ON grid_automation_policy_requests (exchange_connection_id, symbol);
CREATE INDEX IF NOT EXISTS grid_automation_policy_requests_run
    ON grid_automation_policy_requests (run_id, symbol);

-- The binding and its proof are immutable once written (deletion only via the owning cascades).
CREATE OR REPLACE FUNCTION grid_automation_policy_requests_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'grid_automation_policy_requests rows are immutable';
END
$$;

DROP TRIGGER IF EXISTS grid_automation_policy_requests_no_update ON grid_automation_policy_requests;
CREATE TRIGGER grid_automation_policy_requests_no_update
    BEFORE UPDATE ON grid_automation_policy_requests
    FOR EACH ROW EXECUTE FUNCTION grid_automation_policy_requests_immutable();
