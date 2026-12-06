-- a cancelled WAITING order kept updated_at
-- equal to created_at, so the cancel looked instantaneous. The database now
-- records when an order's status last changed, for every Grid type.
-- Additive only: no existing column, value or trading rule changes; rows from
-- before this migration keep NULL (time unknown).
-- Never queue behind running grid work: fail fast instead of blocking the worker.
SET LOCAL lock_timeout = '5s';

ALTER TABLE neutral_grid_orders ADD COLUMN status_changed_at timestamptz;
ALTER TABLE grid_orders ADD COLUMN status_changed_at timestamptz;

CREATE FUNCTION coinhelm_order_status_changed_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
    NEW.status_changed_at := clock_timestamp();
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER neutral_grid_orders_status_changed_at
  BEFORE INSERT OR UPDATE OF status ON neutral_grid_orders
  FOR EACH ROW EXECUTE FUNCTION coinhelm_order_status_changed_at();

CREATE TRIGGER grid_orders_status_changed_at
  BEFORE INSERT OR UPDATE OF status ON grid_orders
  FOR EACH ROW EXECUTE FUNCTION coinhelm_order_status_changed_at();
