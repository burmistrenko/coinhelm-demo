-- ordinary LONG Demo manual ADD_MARGIN durable original identity.
-- Additive metadata only: no existing row, financial plan, amount, reservation or opt-in is migrated.
-- The financial identity of an admitted transfer remains grid_commands.id. Existing rows keep NULL.
ALTER TABLE grid_commands ADD COLUMN IF NOT EXISTS margin_request_id uuid;
ALTER TABLE grid_commands ADD COLUMN IF NOT EXISTS margin_request_payload jsonb;

-- One row per (user, identity): an admitted command or its non-executable tombstone.
CREATE UNIQUE INDEX IF NOT EXISTS grid_commands_margin_request_uidx
  ON grid_commands (user_id, margin_request_id) WHERE margin_request_id IS NOT NULL;

DO $$
BEGIN
  -- Scoped to THIS schema's grid_commands (search_path resolution): another schema's same-named
  -- constraint must never make this table skip its own shape check.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conname = 'grid_commands_margin_request_shape'
                   AND conrelid = 'grid_commands'::regclass) THEN
    ALTER TABLE grid_commands ADD CONSTRAINT grid_commands_margin_request_shape CHECK (
      (margin_request_id IS NULL AND margin_request_payload IS NULL)
      OR (margin_request_id IS NOT NULL AND command = 'ADD_MARGIN'
          AND margin_request_payload IS NOT NULL AND jsonb_typeof(margin_request_payload) = 'object'));
  END IF;
END
$$;

-- The bound identity, its binding/disposition, its owner user/run/account and the bound command kind/coin/amount
-- are immutable once set (an original proof can never be relocated to another run/user/account).
-- Status, error text, processed_at and margin_transfer_state keep their existing worker lifecycle.
CREATE OR REPLACE FUNCTION grid_commands_margin_request_immutable() RETURNS trigger AS $$
BEGIN
  IF OLD.margin_request_id IS NOT NULL AND (
       NEW.margin_request_id IS DISTINCT FROM OLD.margin_request_id
    OR NEW.margin_request_payload IS DISTINCT FROM OLD.margin_request_payload
    OR NEW.user_id IS DISTINCT FROM OLD.user_id
    OR NEW.run_id IS DISTINCT FROM OLD.run_id
    OR NEW.exchange_connection_id IS DISTINCT FROM OLD.exchange_connection_id
    OR NEW.command IS DISTINCT FROM OLD.command
    OR NEW.symbol IS DISTINCT FROM OLD.symbol
    OR NEW.amount_usdt IS DISTINCT FROM OLD.amount_usdt) THEN
    RAISE EXCEPTION 'grid_commands margin request identity is immutable (command %)', OLD.id;
  END IF;
  RETURN NEW;
END
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS grid_commands_margin_request_immutable ON grid_commands;
CREATE TRIGGER grid_commands_margin_request_immutable
  BEFORE UPDATE ON grid_commands
  FOR EACH ROW EXECUTE FUNCTION grid_commands_margin_request_immutable();
