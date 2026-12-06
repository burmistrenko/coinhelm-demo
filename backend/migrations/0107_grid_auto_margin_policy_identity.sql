-- Binance Demo / Bybit Demo only: durable original identity of one explicit auto-margin
-- policy SETTING save (configuration only; never a native transfer, order or command).
--
-- Additive: a new metadata table only. No change to grid_run_symbols, policies, financial plans,
-- grid_commands, auto-margin transfers or any existing row. Live/legacy saves never write here.
--
-- One row = one client request UUID of one user, bound immutably to the reviewed account, run, coin,
-- cycle generation, base policy revision and desired ON/OFF value, with its definitive disposition:
--   APPLIED  - the save committed in the SAME transaction; applied_revision = base_revision + 1.
--   REFUSED  - the admission refused it (nothing written to the policy); non-executable tombstone.
--   SEALED   - explicit user cancel of a never-admitted identity; non-executable tombstone.
-- A late copy of the same identity replays its row and can never be admitted again.
CREATE TABLE IF NOT EXISTS grid_auto_margin_policy_requests (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    request_id uuid NOT NULL,
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id) ON DELETE CASCADE,
    run_id uuid NOT NULL REFERENCES grid_runs(id) ON DELETE CASCADE,
    symbol text NOT NULL CHECK (symbol ~ '^[A-Z0-9]{3,30}$'),
    cycle_generation uuid NOT NULL,
    base_revision integer NOT NULL CHECK (base_revision >= 0),
    enabled boolean NOT NULL,
    disposition text NOT NULL CHECK (disposition IN ('APPLIED', 'REFUSED', 'SEALED')),
    applied_revision integer,
    detail text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, request_id),
    CONSTRAINT grid_auto_margin_policy_requests_proof CHECK (
        (disposition = 'APPLIED' AND applied_revision = base_revision + 1 AND detail IS NULL)
        OR (disposition <> 'APPLIED' AND applied_revision IS NULL AND detail IS NOT NULL AND length(detail) > 0)
    )
);

CREATE INDEX IF NOT EXISTS grid_auto_margin_policy_requests_account
    ON grid_auto_margin_policy_requests (exchange_connection_id, symbol);
CREATE INDEX IF NOT EXISTS grid_auto_margin_policy_requests_run
    ON grid_auto_margin_policy_requests (run_id, symbol);

-- The binding and its proof are immutable once written (deletion only via the owning cascades).
CREATE OR REPLACE FUNCTION grid_auto_margin_policy_requests_immutable() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'grid_auto_margin_policy_requests rows are immutable';
END
$$;

DROP TRIGGER IF EXISTS grid_auto_margin_policy_requests_no_update ON grid_auto_margin_policy_requests;
CREATE TRIGGER grid_auto_margin_policy_requests_no_update
    BEFORE UPDATE ON grid_auto_margin_policy_requests
    FOR EACH ROW EXECUTE FUNCTION grid_auto_margin_policy_requests_immutable();
