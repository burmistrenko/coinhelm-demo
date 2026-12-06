-- optional transport identity for the Demo UPDATE_PROTECTION (ordinary LONG
-- TP/SL) path. Additive only: existing commands, saved plans, TP/SL values and the
-- legacy Live path are unchanged (both columns stay NULL for them).
-- protection_request_payload holds the exact canonical binding (accountId, runId, symbol,
-- cycleGeneration, changes, reviewedCurrent). A non-executable tombstone of an identity that
-- was never admitted (status ERROR, never claimed by the worker) additionally carries
-- {"sealed": true, "disposition": "SEALED"|"REFUSED"}. An admitted command may additionally carry
-- worker runtime metadata {"native": {"state": "ENTERED"|"UNCONFIRMED"|"NOT_SENT", "attempts": n}}
-- (kept outside the binding comparison). No financial value is stored or migrated.
ALTER TABLE grid_commands ADD COLUMN protection_request_id uuid;
ALTER TABLE grid_commands ADD COLUMN protection_request_payload jsonb;
-- One identity per user: the same identity can never be bound to a second account or command.
CREATE UNIQUE INDEX grid_protection_request_identity
    ON grid_commands(user_id, protection_request_id)
    WHERE protection_request_id IS NOT NULL;
-- Read-only shared Demo native-uncertainty guard (user + account + symbol, any run): only identity rows.
-- Index only; no row, value or behaviour of existing (Live/legacy) commands changes.
CREATE INDEX grid_protection_request_symbol
    ON grid_commands(user_id, symbol)
    WHERE protection_request_id IS NOT NULL;
