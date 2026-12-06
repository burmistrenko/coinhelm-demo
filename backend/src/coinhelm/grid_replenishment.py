"""Shared mirrored admission for one opening/closing pair before the final TP.

Risk/cash/native confirmation stay in each existing lifecycle and adapter.
"""
from .grid_ledger import number
from .multi_grid import _close_floor, _snap_up, _snap_down


def closing_target(entry, average, quantity, step, minimum, maker, taker, tick, *, direction, paired):
    entry, average, quantity, step, minimum, maker, taker, tick = (
        number(v, 'replenishment') for v in (entry, average, quantity, step, minimum, maker, taker, tick))
    if (direction not in (1, -1) or min(entry, average, quantity, step, tick) <= 0
            or minimum < 0 or not 0 <= maker < 1 or not 0 <= taker < 1):
        raise ValueError('Replenished pair parameters are unconfirmed.')
    reference = entry if paired else average
    if direction == 1:
        return _snap_up(max(entry + step,
            _close_floor(entry, quantity, minimum, taker, maker),
            _close_floor(reference, quantity, minimum, taker, maker)), tick)
    ceiling = lambda price: (price * (1 - taker) - minimum / quantity) / (1 + maker)
    target = _snap_down(min(entry - step, ceiling(entry), ceiling(reference)), tick)
    if target <= 0:
        raise ValueError('No positive closing price is available for the replenished pair.')
    return target


def opening_room(entry, peer_prices, step, *, direction):
    entry, step = number(entry, 'entry'), number(step, 'step')
    if direction not in (1, -1) or min(entry, step) <= 0:
        raise ValueError('The additional pair step is unconfirmed.')
    return all(direction * (entry - number(price, 'peer')) >= step for price in peer_prices)
