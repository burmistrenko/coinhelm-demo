-- These are automatic strategy mechanics, not optional UI
-- protections. Preserve journals, BUY pause, budget, geometry and TP allocation.
UPDATE grid_run_symbols s SET
    buy_trailing_enabled=true, average_sell_reprice_enabled=true,
    average_sell_basis_enabled=true, buy_reentry_enabled=true,
    adaptive_ladder_enabled=true, updated_at=now()
FROM grid_runs r
WHERE r.id=s.run_id AND r.exchange='BINANCE'
  AND s.sell_strategy='POSITION_AVERAGE' AND s.geometry_parameters IS NOT NULL
  AND s.status IN ('STARTING','RUNNING','RESTARTING');
