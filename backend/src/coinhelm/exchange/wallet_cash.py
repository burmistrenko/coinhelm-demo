"""Read-only native USDT availability; account-wide USD is never labelled USDT."""
from decimal import Decimal, InvalidOperation


def usdt_availability(wallet, exchange, margin_mode=''):
    unknown = dict(availableUsdt=None, availableUsdtBasis=None,
                   availableUsdtMessage='The exchange has not confirmed free USDT.')
    accounts=wallet.get('list') or []
    if len(accounts)!=1:
        return unknown
    coins=[c for c in accounts[0].get('coin',[]) if c.get('coin')=='USDT']
    if len(coins)!=1:
        return unknown
    coin=coins[0]
    if exchange=='BINANCE':
        fields=['availableBalance'];basis='BINANCE_USDT_AVAILABLE_BALANCE'
    elif exchange=='BYBIT' and margin_mode=='ISOLATED_MARGIN':
        fields=['walletBalance','totalPositionIM','totalOrderIM','locked','bonus']
        basis='BYBIT_ISOLATED_USDT_AFTER_NATIVE_RESERVES'
    else:
        return {**unknown, 'availableUsdtMessage':'Free USDT is not confirmed for the current margin mode.'}
    try:
        values=[]
        for field in fields:
            raw=coin.get(field)
            if raw in (None,'') or isinstance(raw,(bool,float)):
                return unknown
            value=Decimal(str(raw))
            if not value.is_finite():
                return unknown
            values.append(value)
        if exchange=='BYBIT' and any(v<0 for v in values):
            return unknown
        free=values[0]-sum(values[1:],Decimal(0))
    except (InvalidOperation,TypeError,ValueError):
        return unknown
    return dict(availableUsdt=format(max(Decimal(0),free),'f'),availableUsdtBasis=basis,
                availableUsdtMessage='After position and open order margin. Grid budgets are not deducted separately.')
