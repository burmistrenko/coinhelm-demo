"""Conservative no-SELL stress for the initial LONG ladder."""

from decimal import Decimal, ROUND_UP

from .exchange.grid_margin import initial_margin_scenario, long_grid_maintenance_tiers
from .grid_position_risk import num, tier


def stress(entry, initial_quantity, buy_prices, cell_quantity, collateral, taker, tick, leverage, tiers):
    entry, quantity, cell, collateral, taker, tick, leverage = map(
        num, (entry, initial_quantity, cell_quantity, collateral, taker, tick, leverage))
    buys = list(map(num, buy_prices))
    if (not buys or min(entry, quantity, cell, tick, leverage, *buys) <= 0 or taker >= 1
            or any(price % tick for price in buys)
            or any(lower >= upper for upper, lower in zip([entry, *buys], buys))):
        raise ValueError('Incomplete or inconsistent BUY levels for liquidation verification.')

    maximum_notional = (quantity + cell * len(buys)) * entry
    # Bound the maintenance rate by all reachable tiers. No future deductions
    # or native order-margin credits are needed for this sufficient test.
    reachable = [row for row in tiers if num(row['notionalFloor']) <= maximum_notional]
    tier([{**row, 'cum': '0'} for row in tiers], maximum_notional)
    floor = Decimal(0)
    for row in sorted(reachable, key=lambda item: num(item['notionalFloor'])):
        cap = num(row['notionalCap'])
        if num(row['notionalFloor']) != floor or cap <= floor:
            raise ValueError('The continuous maintenance margin scale has not been confirmed.')
        floor = cap
    rate = max(num(row['maintMarginRatio']) for row in reachable)
    if not all(0 < num(row['maintMarginRatio']) < 1 - taker for row in reachable):
        raise ValueError('The exchange has not confirmed the maintenance margin rate.')
    if leverage > min(num(row['initialLeverage']) for row in reachable):
        raise ValueError('Leverage exceeds the exchange limit on the BUY execution path.')

    cost = quantity * entry
    fees = cost * taker
    checkpoints = []

    def check(mark, stage):
        required = cost - quantity * mark + quantity * mark * (rate + taker) + fees
        checkpoints.append({'stage': stage, 'price': mark, 'quantity': quantity, 'required': required})

    check(entry, 'ENTRY')
    for price in buys:
        check(price, 'BEFORE_BUY')
        quantity += cell
        cost += cell * price
        fees += cell * price * taker
        check(price, 'AFTER_BUY')
    first = next((row for row in checkpoints if row['required'] >= collateral), None)
    worst = max(row['required'] for row in checkpoints)
    # Round up and leave strict positive equity above the stress requirement.
    increment = Decimal('0.0001')
    deficit = ((worst - collateral) / increment).to_integral_value(rounding=ROUND_UP) * increment if first else Decimal(0)
    if first and collateral + deficit <= worst:
        deficit += increment
    return {'passes': first is None, 'firstFailure': first, 'additionalCollateralUsdt': deficit,
            'requiredCollateralUsdt': worst, 'collateralUsdt': collateral}


def check_ladder(client, symbol, instrument, *, entry, initial_quantity, buy_prices, cell_quantity,
                 taker, leverage, collateral=None, current_mark=None, startup_reserve=0):
    entry, initial_quantity, leverage = map(num, (entry, initial_quantity, leverage))
    if leverage <= 0 or not buy_prices:
        raise ValueError('Leverage or lower BUY are not confirmed.')
    startup_reserve=num(startup_reserve)
    if startup_reserve<0 or (collateral is not None and startup_reserve):
        raise ValueError('You cannot re-add the estimated reserve to the actual collateral.')
    if collateral is None:
        collateral = initial_quantity * initial_margin_scenario(client.exchange, entry, num(buy_prices[-1]), leverage) + startup_reserve
    elif current_mark is None or num(current_mark) <= num(buy_prices[0]):
        raise ValueError('Mark reached the first BUY before placing the ladder.')
    result = stress(entry, initial_quantity, buy_prices, cell_quantity, collateral, taker,
                    instrument['priceFilter']['tickSize'], leverage,
                    long_grid_maintenance_tiers(client, symbol, instrument))
    if not result['passes']:
        first = result['firstFailure']
        stage = {'ENTRY': 'at entry', 'BEFORE_BUY': 'before execution of BUY', 'AFTER_BUY': 'after execution of BUY'}[first['stage']]
        result['message'] = (f'LONG fails the no-SELL price-drop check {stage} at {first["price"]} USDT. Estimated collateral shortfall for this position size over the drop to the lower bound: {result["additionalCollateralUsdt"]} USDT.')
    return result
