-- Each manual recovery still owns exactly one BUY -> SELL. Several SELL legs
-- may remain open; run/account locks serialize new exposure and reconciliation.
DROP INDEX grid_lifebuoy_active;
CREATE INDEX grid_lifebuoy_active ON grid_lifebuoys(run_id,symbol,cycle_generation)
    WHERE status NOT IN ('QUOTED','DONE','STOPPED');
