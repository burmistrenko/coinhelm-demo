"""Shared residual inventory reservation, used by either signed direction."""
from decimal import Decimal


def residual_quantity(position_quantity, reserved):
    position=Decimal(str(position_quantity or '0'))
    values=[Decimal(str(v)) for v in reserved]
    if not position.is_finite() or position<0 or any(not v.is_finite() or v<0 for v in values):
        raise ValueError('The remaining quantity allocated to TP is unconfirmed.')
    return max(Decimal(0),position-sum(values,Decimal(0)))


def native_target(signed_quantity, reserved, requested_price, instrument, book, *, reserve_cap=None):
    """One mirrored residual TP rule, independent of Grid and exchange journal."""
    from decimal import ROUND_CEILING, ROUND_FLOOR
    signed=Decimal(str(signed_quantity));qty=residual_quantity(abs(signed),reserved)
    if reserve_cap is not None:qty=min(qty,Decimal(str(reserve_cap)))
    if not qty or requested_price is None:return None
    def fact(value):
        result=Decimal(str(value))
        if not result.is_finite() or result<=0:raise ValueError('Exchange TP filters are not confirmed.')
        return result
    tick=fact(instrument['priceFilter']['tickSize']);lot=instrument['lotSizeFilter']
    raw=fact(requested_price);bid=fact(book['b'][0][0]);ask=fact(book['a'][0][0])
    if bid>=ask:raise ValueError('The order book for the exchange TP has not been confirmed.')
    price=(raw/tick).to_integral_value(rounding=ROUND_CEILING if signed>0 else ROUND_FLOOR)*tick
    price=max(price,ask) if signed>0 else min(price,bid)
    if price%tick:raise ValueError('The order book does not correspond to the exchange TP step.')
    for key in ('minPrice','maxPrice'):
        bound=instrument['priceFilter'].get(key)
        if bound is not None and Decimal(str(bound))>0 and ((price<Decimal(str(bound))) if key=='minPrice' else (price>Decimal(str(bound)))):
            raise ValueError('TP price exceeds confirmed exchange limits.')
    if (qty%fact(lot['qtyStep']) or qty<fact(lot['minOrderQty'])
            or qty>fact(lot.get('postOnlyMaxOrderQty') or lot['maxOrderQty'])
            or qty*price<fact(lot['minNotionalValue'])):
        raise ValueError('The balance under TP does not pass exchange restrictions.')
    return {'side':'Sell' if signed>0 else 'Buy','quantity':qty,'price':price}


def native_action(target, current, *, visible, replacing=False, changed=False):
    """Journal-neutral decision; an unknown submission/cancellation never replays."""
    if visible:
        if target and not current.get('cancel_sent') and Decimal(str(current['price']))==target['price'] and Decimal(str(current['remaining']))==target['quantity']:
            return 'KEEP'
        return 'CANCEL'
    if current:
        status=current['status']
        if target is None and status in {'CANCELLED','REJECTED','FILLED','DEACTIVATED'}:return 'OFF'
        if status not in {'CANCELLED','REJECTED','FILLED','DEACTIVATED'}:return 'WAIT'
        if status in {'CANCELLED','REJECTED','DEACTIVATED'} and not (replacing or changed):return 'BLOCK'
    return 'CREATE' if target else 'OFF'
