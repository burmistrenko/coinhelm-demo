-- Demo fee fallback.
-- Bybit Demo does not serve /v5/account/fee-rate (ret_code 10001) and keeps executions
-- for 7 days only, so a Demo account that traded only maker could not confirm taker.
-- Demo keeps here the last fee rates the exchange confirmed for the account (from its own
-- executions, refreshed whenever closed trades are archived). Fresh exchange facts always
-- win; this row is used only when the exchange does not confirm a role now.
-- Additive only: no existing column, value or trading rule changes.
SET LOCAL lock_timeout = '5s';

CREATE TABLE demo_fee_confirmed (
 exchange_connection_id uuid PRIMARY KEY REFERENCES exchange_connections(id) ON DELETE CASCADE,
 maker_fee_rate numeric CHECK (maker_fee_rate >= 0 AND maker_fee_rate < 1),
 maker_confirmed_at timestamptz,
 maker_evidence jsonb,
 taker_fee_rate numeric CHECK (taker_fee_rate >= 0 AND taker_fee_rate < 1),
 taker_confirmed_at timestamptz,
 taker_evidence jsonb,
 updated_at timestamptz NOT NULL DEFAULT now()
);
