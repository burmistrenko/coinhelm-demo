"""Read-only stress envelope for the orders currently resting on a Neutral grid."""
from decimal import Decimal

from .exchange.grid_margin import initial_margin_scenario
from .grid_position_risk import num, position_direction, tier

ZERO = Decimal(0)


def reversal_analysis(position, instrument, risk, orders, taker, target_pct, available):
    size, average, mark, leverage = map(num, (position['size'], position['avgPrice'], position['markPrice'], position['leverage']))
    target = num(target_pct) / 100
    taker = num(taker)
    tick = num(instrument['priceFilter']['tickSize'])
    direction = position_direction(position['side'])
    by_side = {1: [], -1: []}
    for order in orders:
        by_side[position_direction(order['side'])].append((num(order['price']), num(order['leavesQty'])))
    prices = [mark] + [price for entries in by_side.values() for price, _ in entries]
    low, high = min(prices), max(prices)
    scenarios = []
    if by_side[-direction]:
        for side in (direction, -direction):
            entries = by_side[side]
            maximum = size * direction * side + sum((qty for _, qty in entries), ZERO)
            if maximum <= ZERO:
                continue  # Partial fills cannot produce a position of this side.
            basis = [price for price, _ in entries]
            if side == direction:
                basis.append(average)
            entry = max(basis) if side == 1 else min(basis)
            adverse = low if side == 1 else high
            limit = adverse * (1 - side * target)
            base = initial_margin_scenario(risk['exchange'], entry, adverse, leverage)

            # The highest reachable rate, without deduction, also bounds smaller
            # partial fills. Widen the native tier check to cover the stress horizon.
            cap_price = max(high, average, limit, entry + base)
            cap_notional = maximum * cap_price
            tier(risk['brackets'], cap_notional)
            rates = [num(row['maintMarginRatio']) for row in risk['brackets'] if num(row['notionalFloor']) <= cap_notional]
            rate = max(rates + [num(risk.get('rate', '0'))])
            if not ZERO < rate < 1:
                raise ValueError('The exchange has not confirmed the maintenance margin for the reversal.')
            collateral = base - high * taker - tick
            # Reserve fees at the adverse price as part of the maintenance bound.
            maintenance = rate + taker
            if maintenance >= 1:
                raise ValueError('The calculated collateral rate for the reversal is incorrect.')
            liquidation = max(ZERO, (side * entry - collateral) / (side - maintenance))
            distance = side * (adverse - liquidation) / adverse * 100
            scenarios.append(dict(
                kind='AFTER_REDUCTION' if side == direction else 'REVERSAL',
                side='LONG' if side == 1 else 'SHORT', maximumQuantity=str(maximum),
                adverseMark=str(adverse), entryPrice=str(entry), liquidationPrice=str(liquidation),
                distancePct=str(distance), meetsTarget=distance >= num(target_pct),
            ))

    open_size = sum((qty for entries in by_side.values() for _, qty in entries), ZERO)
    # Full notional IM plus fees and a per-filled-unit loss bound, without
    # credit for existing order reserves or collateral released on closing.
    loss_per_unit = max(high - low, abs(average - low), abs(average - high))
    cash = open_size * (high / leverage + loss_per_unit) + (open_size + size) * high * taker if open_size else ZERO
    cash_confirmed = not cash or (available is not None and available >= cash)
    return dict(scenarios=scenarios, lowerMark=str(low), upperMark=str(high),
                requiredFreeUsdt=str(cash), availableFreeUsdt=str(available) if available is not None else None,
                cashConfirmed=cash_confirmed, meetsTarget=all(row['meetsTarget'] for row in scenarios) and cash_confirmed)
