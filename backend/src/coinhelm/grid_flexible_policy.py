"""Automatic shared POSITION_AVERAGE strategy policy; not user switches."""
from typing import Any


def apply_flexible_policy(connection: Any, run_id: Any, symbol: str) -> None:
    # Read the saved strategy/geometry after creation or recalculation, not the
    # previous cycle's values. Keep operation journals and protective switches.
    connection.execute(
        """UPDATE grid_run_symbols s SET
            buy_trailing_enabled=true, average_sell_reprice_enabled=true,
            average_sell_basis_enabled=true, buy_reentry_enabled=true,
            adaptive_ladder_enabled=true, partial_buy_sells_enabled=true,
            budget_margin_enabled=true, budget_margin_rebalance_enabled=true
        FROM grid_runs r WHERE r.id=s.run_id AND s.run_id=%s AND s.symbol=%s
            AND r.exchange IN ('BINANCE','BYBIT') AND s.sell_strategy='POSITION_AVERAGE'
            AND s.initial_tp_reserve_quantity > 0""",
        (run_id, symbol),
    )

    connection.execute("""UPDATE grid_run_symbols SET buy_trailing_enabled=false,
        average_sell_reprice_enabled=false,average_sell_basis_enabled=false,
        adaptive_ladder_enabled=false,buy_reentry_enabled=false
        WHERE run_id=%s AND symbol=%s AND sell_strategy='SOURCE_PAIRS_V1'""", (run_id,symbol))
