"""Frozen explicit geometry, with unchanged legacy center indexing."""
from decimal import Decimal


def extra_capital(symbol):
    value = symbol.get('extra_buy_capital') or {}
    return value if value.get('generation') == str(symbol.get('cycle_generation')) else {}


def inventory_cap(symbol):
    restored = symbol.get('restoration_state') or {}
    if restored.get('generation') == str(symbol.get('cycle_generation')):
        return (Decimal(restored['inventoryCap'])
                + Decimal(str(extra_capital(symbol).get('quantity', 0)))
                - Decimal(restored['extraQuantityAtRestore']))
    return (Decimal(str(symbol['initial_market_quantity']))
            + Decimal(str(symbol['quantity_per_cell'])) * buy_count(symbol)
            + Decimal(str(extra_capital(symbol).get('quantity', 0))))


def buy_count(symbol):
    geometry = symbol.get("geometry_parameters") or {}
    return int(geometry["buyCells"]) if geometry else int(symbol["grid_count"]) // 2


def request_geometry(config):
    if config.step_pct is None:
        return None
    return dict(stepPct=str(config.step_pct), buyCells=config.buy_cells,
                reserveAllocationPolicy=config._reserve_allocation_policy if config.position_build_mode=='GRADUAL' else 'UPFRONT_FULL_RESERVE_V1',
                positionBuildMode=config.position_build_mode, positionBuildStart=config.position_build_start,
                initialPositionCells=config.initial_position_cells,
                sellCells=config.sell_cells, takeProfitPct=str(config.take_profit_pct) if config.take_profit_pct is not None else None,
                tpReferencePolicy=config._tp_reference_policy, tpCellIncluded=config._tp_cell_included)
