"""Native maintenance/leverage tiers for a flat-start budget projection."""
from decimal import Decimal
from ..trading_budget import amount


def maintenance_bound(client, symbol, instrument, maximum_notional, leverage):
    if client.exchange == 'BINANCE':
        rows=instrument.get('leverageBrackets')
        if not isinstance(rows,list) or not rows:
            raise ValueError('Binance did not confirm margin tiers for the launch check.')
        tiers=[(amount(r['notionalFloor']),amount(r['notionalCap']),amount(r['maintMarginRatio']),amount(r['initialLeverage'])) for r in rows]
    elif client.exchange == 'BYBIT':
        rows=client.risk_limits(symbol).get('list')
        if not isinstance(rows,list) or not rows:
            raise ValueError('Bybit did not confirm risk tiers for the launch check.')
        floor=Decimal(0);tiers=[]
        for r in sorted(rows,key=lambda r:amount(r['riskLimitValue'])):
            cap=amount(r['riskLimitValue']);tiers.append((floor,cap,amount(r['maintenanceMargin']),amount(r['maxLeverage'])));floor=cap
    else:raise ValueError('Exchange adapter is not confirmed.')
    floor=Decimal(0);reachable=[];covered=False
    for low,cap,rate,maximum in sorted(tiers):
        if low!=floor or cap<=low or not 0<rate<1 or maximum<=0:
            raise ValueError('Incomplete exchange maintenance margin tiers.')
        floor=cap
        if low<=maximum_notional:reachable.append((rate,maximum))
        if low<=maximum_notional<cap:covered=True
    if not covered or not reachable or leverage>min(v[1] for v in reachable):
        raise ValueError('Leverage or size exceed the exchange launch limits.')
    # Zero future deduction is a conservative engineering bound, not the
    # exchange's measured positionMM or independent liquidation confirmation.
    return max(v[0] for v in reachable)
