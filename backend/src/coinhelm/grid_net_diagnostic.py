"""Explain an existing NET rejection without changing economic admission."""
from decimal import Decimal, ROUND_CEILING


class NetProfitError(ValueError):
    show_detail = True


def detail(*, quantity, low, high, center, tick, minimum, low_fee, high_fee,
           step, config, direction):
    q, lo, hi, center, tick, minimum, lf, hf = map(Decimal, map(str,
        (quantity, low, high, center, tick, minimum, low_fee, high_fee)))
    if min(q, center, tick) <= 0:
        return 'Quantity and prices are unconfirmed for the minimum NET explanation.'
    show = lambda value: format(Decimal(value).quantize(Decimal('.00000001')), 'f').rstrip('0').rstrip('.').replace('.', ',') or '0'
    gross = q * (hi - lo)
    fees = q * (lo * lf + hi * hf)
    # Hold the upper price and lot fixed. This is an exact tick-rounded bound
    # for the displayed pair, not a globally optimized/requoted whole grid.
    gap = ((minimum / q + hi * (lf + hf)) / (1 + lf) / tick).to_integral_value(rounding=ROUND_CEILING) * tick
    if minimum == 0 and gap * (1 + lf) <= hi * (lf + hf):
        gap += tick  # Existing admission requires strictly positive NET.
    unit = config.get('symbol', '').removesuffix('USDT')
    text = (f'The step does not cover fees or the requested minimum NET. Configured step: {step}%. Worst estimated pair: {show(lo)} ↔ {show(hi)} USDT; difference {show(hi-lo)} USDT ({show((hi-lo)/center*100)}% from center). Cell quantity: {show(q)} {unit}. Gross profit: {show(gross)} USDT; fees for both legs: {show(fees)} USDT (lower price: {show(lf*100)}%, upper: {show(hf*100)}%); NET: {show(gross-fees)} USDT. Your minimum: {show(minimum)} USDT. '
        + ('SHORT/Neutral: the higher maker/taker rate is conservatively used for both legs. ' if direction in {'SHORT','NEUTRAL'} else '') +
        f'\nMinimum price difference for this pair with the same quantity and upper price: {show(gap)} USDT (equivalent to a {show(gap/center*100)}% step from center). After changing the step, recalculate the full grid: quantity, reserve and rounding may change. ')
    if config.get('positionBuildMode') == 'GRADUAL':
        cells = config.get('initialPositionCells') if config.get('positionBuildStart') == 'SEEDED' else 0
        opening = 'SELL' if direction == 'SHORT' else 'BUY'
        count = config['sellCells'] if direction == 'SHORT' else config['buyCells']
        text += (f'\nGradual build: start {cells} cells = {show(q*cells)} {unit}. One entry {opening}-cell: {show(q)} {unit} (about {show(q*center)} USDT notional). Entry ladder: {count} cells; position limit {show(q*(cells+count))} {unit}. With no position, one entry cell is initially admitted; further cells follow the existing budget window. ')
    return text + 'Launch blocked; parameters unchanged.'
