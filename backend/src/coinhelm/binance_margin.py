"""Explicit per-symbol margin changes from account settings, never a UTA mode."""
import re
from datetime import datetime, timezone

from .exchange.binance_futures import BinanceFuturesError


def normalized_symbols(values):
    symbols = list(dict.fromkeys(str(value).strip().upper() for value in values))
    if not symbols or any(not re.fullmatch(r'[A-Z0-9]{2,30}USDT',symbol) for symbol in symbols):
        raise ValueError('Specify USDT pairs, for example BTCUSDT, ETHUSDT.')
    return symbols


def update_isolated_margin(client, symbols):
    """Report partial/uncertain batches honestly; never retry writes or cancel."""
    results=[]
    for symbol in normalized_symbols(symbols):
        try:
            previous=client.symbol_margin_mode(symbol)
            if previous != 'ISOLATED_MARGIN':
                try:
                    client.set_margin_mode('ISOLATED_MARGIN',symbol=symbol)
                except BinanceFuturesError as exc:
                    if exc.rejected:
                        results.append({'symbol':symbol,'status':'BLOCKED','marginMode':previous,'error':str(exc)})
                        continue
                    # Unknown response: only read the setting, never resend.
            confirmed=client.symbol_margin_mode(symbol)
            if confirmed == 'ISOLATED_MARGIN':
                results.append({'symbol':symbol,'status':'ALREADY_SET' if previous==confirmed else 'CHANGED','marginMode':confirmed})
            else:
                results.append({'symbol':symbol,'status':'UNCONFIRMED','marginMode':confirmed,'error':'Binance has not confirmed Isolated. Check the mode again.'})
        except BinanceFuturesError as exc:
            results.append({'symbol':symbol,'status':'UNCONFIRMED','marginMode':None,'error':str(exc)})
    return {'items':results,'asOf':datetime.now(timezone.utc).isoformat()}
