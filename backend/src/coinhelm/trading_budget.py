"""Shared cash arithmetic. Exchange facts remain in the native adapters.

The two half-budget envelopes are an owner-selected strategy rule. Fee bounds
are existing conservative Grid assumptions, not a native wallet measurement.
"""
from decimal import Decimal, InvalidOperation, ROUND_FLOOR

POLICY = 'BALANCED_SIDES_V1'
LEGACY = 'LEGACY'
ZERO = Decimal(0)


def amount(value):
    if isinstance(value, (bool, float)) or value in (None, ''):
        raise ValueError('The budget amount has not been confirmed.')
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError('The budget amount has not been confirmed.') from exc
    if not result.is_finite():
        raise ValueError('The budget amount has not been confirmed.')
    return result


def available_after_reservations(native_available, reserved=ZERO):
    if native_available is None:
        return None
    reserve = amount(reserved)
    if reserve < ZERO:
        raise ValueError('The fund reserve cannot be negative.')
    return max(ZERO, amount(native_available) - reserve)


def capital_required(margin, entry_fee=ZERO, exit_fee=ZERO, funding=ZERO):
    values = list(map(amount, (margin, entry_fee, exit_fee, funding)))
    if any(value < ZERO for value in values):
        raise ValueError('Collateral and expense reserves must be non-negative.')
    return sum(values, ZERO)


def grid_capital(notional, leverage, maker, taker):
    notional, leverage, maker, taker = map(amount, (notional, leverage, maker, taker))
    if notional < ZERO or leverage <= ZERO or not 0 <= maker < 1 or not 0 <= taker < 1:
        raise ValueError('Volume, leverage or fees for the budget are not confirmed.')
    fee = notional * max(maker, taker)
    return capital_required(notional / leverage, fee, fee)


def side_budgets(budget):
    budget = amount(budget)
    if budget <= ZERO:
        raise ValueError('The budget must be greater than zero.')
    half = budget / 2
    return dict(positionBudgetUsdt=str(half), openingBudgetUsdt=str(half), splitPct='50')


def paired_quantity(budget, first_unit_capital, second_unit_capital, qty_step, *, fixed=None, ceiling=None):
    """One paired lot, each envelope independent; spare cash never enlarges entry."""
    budget, first, second, step = map(amount, (budget, first_unit_capital, second_unit_capital, qty_step))
    if min(budget, first, second, step) <= ZERO:
        raise ValueError('Two sides of the budget or volume step are not confirmed.')
    maximum = min(budget / 2 / first, budget / 2 / second)
    if ceiling is not None:
        maximum = min(maximum, amount(ceiling))
    qty = amount(fixed) if fixed is not None else (maximum / step).to_integral_value(rounding=ROUND_FLOOR) * step
    if qty < ZERO or qty % step or max(qty * first, qty * second) > budget / 2:
        raise ValueError('The volume does not fit into equal half of the budget. Recalculate the grid.')
    return qty


def balanced_long(symbol):
    return symbol.get('budget_allocation_policy') == POLICY


def startup_edge_projection(side, entry, initial_quantity, first_price, cell_quantity, leverage, maker, taker, tick, maintenance_rate, *, allow_flat=False):
    """Necessary flat-start prefix scenario, using existing Grid fee bounds.

    This is a planning estimate. Runtime admission still needs the actual
    native wallet/liquidation/MM and complete fresh order/position facts.
    """
    from .grid_auto_margin import TRIGGER_PCT
    entry,q,first,cell,lev,maker,taker,tick,rate=map(amount,
        (entry,initial_quantity,first_price,cell_quantity,leverage,maker,taker,tick,maintenance_rate))
    if side not in {'Buy','Sell'} or min(entry,first,cell,lev,tick,rate)<=0 or q<0 or (q==0 and not allow_flat):
        raise ValueError('The test parameters for both ladders have not been confirmed.')
    direction=Decimal(1) if side=='Buy' else Decimal(-1)
    mark=max(entry,first) if side=='Sell' else min(entry,first)
    limit=mark*(1-direction*TRIGGER_PCT/100)
    fee=max(maker,taker);cost=q*entry;collateral=cost/lev;paid=cost*fee
    required_before=direction*(cost-q*limit)+q*limit*(rate+fee)+paid+q*tick
    filled=q+cell;filled_cost=cost+cell*first
    # Lower of both supported adapters' initial-margin credits. No profit or
    # unconfirmed cash transfer is credited to the starting wallet.
    credit=cell*min(first,mark)/lev
    required_after=direction*(filled_cost-filled*limit)+filled*limit*(rate+fee)+paid+cell*first*fee+filled*tick-credit
    required=max(required_before,required_after)
    result=dict(passes=required<=collateral,estimatedInitialCollateralUsdt=str(collateral),
        requiredInitialCollateralUsdt=str(required),edgePct=str(TRIGGER_PCT),basis='NATIVE_TIERS_AND_CONSERVATIVE_GRID_FEE_PROJECTION')
    if not result['passes']:
        raise ValueError('Before opening a position: the first opening cell does not provide a 3% distance to liquidation at the selected leverage, step and fees.')
    return result
