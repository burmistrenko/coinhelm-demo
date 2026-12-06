"""Shared partial-fill rule for every Grid type (LONG, SHORT, Neutral).

Owner instructionone mechanic for partial executions in all Grid
types; differences only where the strategy makes them unavoidable. Storage
adapters (grid_partial_buys for LONG tables, grid_neutral_partial for the
signed SHORT/Neutral tables) supply facts and persist the result; the decision
itself lives only here.

Rule (pure, Decimal-only):
- new part = exact native cumulative execution - quantity already allocated to
  parts of the same opening order, rounded down to the native lot step;
- a part below native minimum quantity or minimum notional at its closing
  price waits (it accumulates into the next part);
- while the opening still rests, a part also waits if it would leave a resting
  remainder below those minimums (that last piece could never get its own
  close) — for all Grid types;
- a part's minimum NET = configured whole-cell minimum * part / whole-cell lot.
"""
from decimal import Decimal, ROUND_DOWN

ZERO = Decimal('0')


def _d(value, name):
    try:
        result = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001 - explicit safe block
        raise ValueError(f'Value not confirmed: {name}.') from exc
    if not result.is_finite():
        raise ValueError(f'Value not confirmed: {name}.')
    return result


def sendable(quantity, price, lot):
    return (quantity >= _d(lot['minOrderQty'], 'minimum quantity')
            and quantity * price >= _d(lot['minNotionalValue'], 'minimum notional'))


def next_part(*, executed, allocated, requested, lot, close_price, remainder_price,
              resting, remainder_guard=True):
    """Return (quantity, endpoint) of the next closing part, or (None, reason).

    `resting` is True while the opening order still rests natively (not Filled
    and not terminal). `remainder_guard` is False only for legacy LONG cycles
    admitted before the alignment.
    """
    executed = _d(executed, 'executed quantity')
    allocated = _d(allocated, 'allocated quantity')
    requested = _d(requested, 'order quantity')
    close_price = _d(close_price, 'closing price')
    step = _d(lot['qtyStep'], 'quantity step')
    if step <= ZERO or close_price <= ZERO:
        raise ValueError('No confirmed quantity step or closing price.')
    if not ZERO <= allocated <= executed <= requested:
        raise ValueError('Partial closes do not match the order\'s execution.')
    part = ((executed - allocated) / step).to_integral_value(rounding=ROUND_DOWN) * step
    if part <= ZERO:
        return None, 'NOTHING_NEW'
    if not sendable(part, close_price, lot):
        return None, 'BELOW_EXCHANGE_MINIMUM'
    remainder = requested - allocated - part
    if (remainder_guard and resting and remainder > ZERO
            and not sendable(remainder, _d(remainder_price, 'remainder price'), lot)):
        return None, 'REMAINDER_WOULD_BE_UNSENDABLE'
    return part, allocated + part


def part_minimum(cell_minimum, part, cell_quantity):
    cell_quantity = _d(cell_quantity, 'cell quantity')
    if cell_quantity <= ZERO:
        raise ValueError('No confirmed cell quantity.')
    return _d(cell_minimum or 0, 'cell minimum NET') * _d(part, 'part') / cell_quantity
