"""Shared Grid TP distance from the last planned closing order."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext

POLICY = 'LAST_CLOSING_ORDER_V1'
DEFAULT_PCT = Decimal('0.5')


def target(edge, tick, direction, percent=None):
    edge, tick = Decimal(str(edge)), Decimal(str(tick))
    percent = DEFAULT_PCT if percent is None else Decimal(str(percent))
    if (direction not in (-1, 1) or not all(v.is_finite() for v in (edge,tick,percent))
            or min(edge,tick,percent)<=0 or percent>=100):
        raise ValueError('The edge of the closing ladder, price step or TP from 0 to 100% are not confirmed.')
    with localcontext() as context:
        context.prec=50
        raw=edge*(1+direction*percent/100)
        result=(raw/tick).to_integral_value(rounding=ROUND_CEILING if direction>0 else ROUND_FLOOR)*tick
    if result<=0:raise ValueError('TP after rounding must be greater than zero.')
    return result
