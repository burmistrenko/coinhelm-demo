-- Shared average-basis strategy. Historical terminal cycles remain untouched.
-- No new orders, positions, fees, budgets, controls or operation journals here.
UPDATE grid_run_symbols s SET
    buy_trailing_enabled=true, average_sell_reprice_enabled=true,
    average_sell_basis_enabled=true, buy_reentry_enabled=true,
    adaptive_ladder_enabled=true, partial_buy_sells_enabled=true,
    budget_margin_enabled=true, budget_margin_rebalance_enabled=true, updated_at=now()
FROM grid_runs r
WHERE r.id=s.run_id AND r.exchange IN ('BINANCE','BYBIT')
  AND s.sell_strategy='POSITION_AVERAGE' AND s.initial_tp_reserve_quantity > 0
  AND s.status IN ('STARTING','RUNNING','RESTARTING');
