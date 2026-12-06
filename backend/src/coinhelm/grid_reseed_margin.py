"""Shared pre-FOK liquidation protection; native facts stay in grid_margin.

The normal maker ladder is not rewritten. Any inventory change invalidates the
frozen attempt. No future BUY initial-margin transfer or SELL profit is credited.
"""
from decimal import Decimal

from .grid_extra_buy import num, ceil, tier, liquidation
from .exchange.grid_margin import risk_facts, projection_brackets, stable, proven_zero_liquidation

ZERO = Decimal(0)


def calculate(symbol, position, instrument, risk, price, *, target=None, release='0'):
    q, avg, mark, liq = (num(position[k]) for k in ('size', 'avgPrice', 'markPrice', 'liqPrice'))
    qty, leverage = num(symbol['quantity_per_cell']), num(symbol['leverage'])
    tick, price = num(instrument['priceFilter']['tickSize']), num(price)
    taker = num(symbol['taker_fee_rate'])
    wallet, multiplier = num(risk['collateral']), num(risk['marginMultiplier'])
    if (position.get('side') != 'Buy' or str(position.get('positionIdx')) != '0'
            or min(q, avg, mark, qty, leverage, tick, price, multiplier) <= 0
            or not 0 <= liq < mark or num(position['leverage']) != leverage or not 0 <= taker < 1):
        raise ValueError('Native data for liquidation protection before the additional buy for SELL is unavailable.')
    modeled = liquidation(q, q*avg, wallet, risk['currentBrackets'])
    if liq == ZERO and (risk['exchange']!='BINANCE' or not proven_zero_liquidation(position) or modeled != ZERO):
        raise ValueError('A zero liquidation price has not been confirmed by native collateral and the exchange model.')
    if abs(modeled - liq) > tick:
        raise ValueError('The calculated liquidation price differs from the exchange value; the additional buy for SELL is blocked.')
    target = (mark-liq)/mark if target is None else num(target)
    if not 0 < target <= 1:
        raise ValueError('No fixed distance-to-liquidation percentage is available.')
    maximum = (q+qty)*max(mark, avg, price, num(symbol['take_profit_price']))
    tier(risk['brackets'], maximum)
    bracket = next(b for b in risk['brackets'] if num(b['notionalFloor']) <= maximum < num(b['notionalCap']))
    if leverage > num(bracket['initialLeverage']):
        raise ValueError('The new volume exceeds the native leverage limit.')
    brackets = projection_brackets(risk, maximum)
    lowest = min(mark, price)
    limit = lowest*(1-target)
    wallet -= num(release)
    required = ZERO
    stages = []
    for filled in (0, 1):
        size, cost, fees = q+qty*filled, q*avg+qty*price*filled, qty*price*taker*filled
        rate, deduction = tier(brackets, size*limit)
        need = cost-size*limit+max(ZERO, size*limit*rate-deduction)+fees*multiplier+size*limit*taker*multiplier+size*tick
        required = max(required, need-wallet)
        stages.append(dict(quantity=str(size), cost=str(cost), openingFees=str(fees)))
    margin = ceil(max(ZERO, required)/multiplier, Decimal('.0001'))
    for stage in stages:
        projected = liquidation(num(stage['quantity']), num(stage['cost']),
            wallet+margin*multiplier-num(stage['openingFees'])*multiplier, brackets)
        stage.update(liquidation=str(projected), distancePct=str((lowest-projected)/lowest*100))
    return dict(marginUsdt=str(margin), targetDistancePct=str(target*100), size=str(q), average=str(avg),
                risk=risk, tick=str(tick), mark=str(mark), currentLiquidation=str(liq), price=str(price), stages=stages)


def snapshot(client, symbol, price, *, target=None, release='0'):
    from .grid_flexible_cash import margin_mode
    if margin_mode(client, symbol['symbol']) != 'ISOLATED_MARGIN':
        raise ValueError('Protection for an additional buy requires Isolated margin.')
    raw = next((p for p in client.position(symbol['symbol'])['list']
                if p['symbol'] == symbol['symbol'] and num(p['size']) > 0), None)
    if raw is None:
        raise ValueError('The position is not confirmed before the defense of the additional purchase.')
    instrument = next(i for i in client.instrument_info(symbol['symbol'])['list'] if i['symbol'] == symbol['symbol'])
    fees = [f for f in client.fee_rate(symbol['symbol'])['list'] if f['symbol'] == symbol['symbol']]
    if len(fees) != 1:
        raise ValueError('The current repurchase fee has not been confirmed.')
    if (num(fees[0]['takerFeeRate']) > num(symbol['taker_fee_rate'])
            or num(fees[0]['makerFeeRate']) > num(symbol['maker_fee_rate'])):
        raise ValueError('Exchange fee rates exceed the rates used in the saved reserves and SELL floor; a new calculation is required.')
    symbol = dict(symbol, taker_fee_rate=max(num(symbol['taker_fee_rate']), num(fees[0]['takerFeeRate'])))
    risk = risk_facts(client, symbol['symbol'], raw, instrument, num(symbol['taker_fee_rate']))
    latest = next((p for p in client.position(symbol['symbol'])['list'] if p['symbol'] == symbol['symbol']), {})
    if not stable(latest, risk):
        raise ValueError('Native data changed during the calculation of repurchase protection.')
    return calculate(symbol, latest, instrument, risk, price, target=target, release=release)
