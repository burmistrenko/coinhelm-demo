"""Display-only read sharing. Never used for trading admission or worker reads."""
from copy import deepcopy
from collections import OrderedDict
import threading
import time
from weakref import WeakValueDictionary

_LOCK = threading.Lock()
_FLIGHTS = WeakValueDictionary()
_VALUES = OrderedDict()


def public_snapshot(key, load):
    with _LOCK:
        flight = _FLIGHTS.get(key)
        if flight is None:
            flight = threading.Lock()
            _FLIGHTS[key] = flight
    with flight:
        with _LOCK:
            saved = _VALUES.get(key)
        if saved and time.monotonic() < saved[0]:
            if saved[2]:
                from .exchange.bybit import BybitError
                raise BybitError(saved[1], ret_code=saved[2][0], retry_after_seconds=saved[0]-time.monotonic())
            return deepcopy(saved[1])
        try:
            result = load()
        except Exception as exc:
            if getattr(exc, 'rate_limited', False):
                delay = getattr(exc, 'retry_after_seconds', None) or 2
                with _LOCK:
                    _VALUES[key] = (time.monotonic()+delay, str(exc), (getattr(exc, 'ret_code', None),))
                    while len(_VALUES)>256: _VALUES.popitem(last=False)
            raise
        with _LOCK:
            _VALUES[key] = (time.monotonic()+10, deepcopy(result), None)
            _VALUES.move_to_end(key)
            while len(_VALUES)>256: _VALUES.popitem(last=False)
        return result


class OperationReads:
    """Only identical read methods within ONE account-bound UI operation."""
    def __init__(self, client, values, scope):
        self.client, self.values, self.scope = client, values, scope

    def __getattr__(self, name):
        method = getattr(self.client, name)
        if name not in {'instrument_info','ticker','orderbook','open_interest','wallet_balance',
                        'account_info','positions','position','open_orders','fee_rate','symbol_margin_mode'}:
            return method
        def read(*args, **kwargs):
            key = (self.scope, name, args, tuple(sorted(kwargs.items())))
            if key not in self.values:
                self.values[key] = deepcopy(method(*args, **kwargs))
            return deepcopy(self.values[key])
        return read
