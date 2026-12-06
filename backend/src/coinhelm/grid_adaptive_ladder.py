"""Scoped ladder spacing; caller holds the existing run lock and cash proofs."""
from decimal import Decimal, ROUND_DOWN
from .grid_ledger import number
from .multi_grid import _snap_up


def step_size(levels):
    prices = sorted(number(v['price'], 'saved level') for v in levels)
    if len(prices) < 2 or any(b <= a for a, b in zip(prices, prices[1:])):
        raise ValueError('Incomplete adaptive grid geometry.')
    return min(b-a for a, b in zip(prices, prices[1:]))


def sell_target(floor, tick, levels, ladder, own_id=None, *, own_floor=None):
    step = step_size(levels)
    predecessors = []
    for item in ladder:
        if own_id is not None and str(item['id']) == str(own_id):
            break
        predecessors.append(item)
    if own_id is not None and len(predecessors) == len(ladder):
        raise ValueError('SELL not found in the current ladder.')
    target = _snap_up(number(floor, 'SELL floor'), number(tick, 'tick')) + step*len(predecessors)
    if own_floor is not None:
        # A reseeded cell's own cap is a minimum for that cell, not the
        # baseline to which its ladder rank is added a second time.
        target = max(target, number(own_floor, 'own SELL floor'))
    if predecessors:
        target = max(target, max(number(v['price'], 'preceding SELL') for v in predecessors)+step)
    return _snap_up(target, number(tick, 'tick'))


def free_buy_price(base, step, occupied, tick):
    """Highest tick at/below base with one step clear of every owned BUY.

    Existing BUYs need not share the new market anchor's lattice. Jump to the
    lower boundary of a collision, rather than skipping a whole market step.
    Never amends another intention.
    """
    price = number(base, 'BUY base');step = number(step, 'step');tick = number(tick, 'tick')
    if step <= 0 or tick <= 0:
        raise ValueError('There is no positive BUY step or tick.')
    price = (price/tick).to_integral_value(rounding=ROUND_DOWN)*tick
    prices = [number(v, 'occupied BUY') for v in occupied]
    # Each downward jump permanently clears at least one blocking interval.
    for _ in range(len(prices)+1):
        collisions = [v for v in prices if abs(price-v) < step]
        if price > 0 and not collisions:
            return price
        if price <= 0 or not collisions:
            break
        price = (min(v-step for v in collisions)/tick).to_integral_value(rounding=ROUND_DOWN)*tick
    raise ValueError('There is no free BUY level in a given step.')


def free_sell_price(base, step, occupied, tick):
    """Lowest native SELL at/above base with a full saved step to other cells."""
    price=number(base,'SELL base');step=number(step,'step');tick=number(tick,'tick')
    if step<=0 or tick<=0:raise ValueError('There is no positive SELL step or tick.')
    price=_snap_up(price,tick);prices=[number(v,'occupied SELL') for v in occupied]
    for _ in range(len(prices)+1):
        collisions=[v for v in prices if abs(price-v)<step]
        if price>0 and not collisions:return price
        if not collisions:break
        price=_snap_up(max(v+step for v in collisions),tick)
    raise ValueError('There is no free SELL level in a given step.')
