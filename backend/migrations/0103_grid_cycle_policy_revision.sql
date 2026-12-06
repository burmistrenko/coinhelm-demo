-- Demo cycle-command context metadata; existing financial parameters unchanged.
ALTER TABLE grid_run_symbols ADD COLUMN cycle_policy_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE grid_worker_heartbeat ADD COLUMN cycle_context_worker_id text;

-- Invalidate queued Demo confirmations when another path changes the policy.
-- Live rows retain their existing values and execution path.
CREATE FUNCTION grid_demo_cycle_policy_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.stop_after_cycle IS DISTINCT FROM OLD.stop_after_cycle
       AND EXISTS (SELECT 1 FROM grid_runs WHERE id=NEW.run_id AND trading_mode='DEMO') THEN
        NEW.cycle_policy_revision=GREATEST(NEW.cycle_policy_revision,OLD.cycle_policy_revision+1);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER grid_demo_cycle_policy_fence BEFORE UPDATE OF stop_after_cycle ON grid_run_symbols
    FOR EACH ROW EXECUTE FUNCTION grid_demo_cycle_policy_fence();
