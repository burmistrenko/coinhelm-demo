"""Deduplicate dashboard reads only; execution reads never use this cache."""
from copy import deepcopy
from datetime import datetime, timezone
import threading
import time

_LOCK = threading.Lock()
_KEYS = {}
_CACHE = {}
TTL = {
    '/fapi/v3/positionRisk': 3,
    '/fapi/v3/account': 3,
    '/fapi/v2/balance': 3,
    '/fapi/v1/openOrders': 10,
    '/fapi/v1/openAlgoOrders': 10,
    '/fapi/v1/positionMargin/history': 10,
    '/fapi/v1/symbolConfig': 30,
    '/fapi/v1/ticker/24hr': 10,
    '/fapi/v1/premiumIndex': 3,
}


def snapshot(key, ttl, load):
    with _LOCK:
        lock = _KEYS.setdefault(key, threading.Lock())
    with lock:
        previous = _CACHE.get(key)
        if previous is not None and time.monotonic() - previous[0] < ttl:
            return deepcopy(previous[1]), previous[2]
        value = load()  # Error never becomes a successful/stale cache response.
        as_of = datetime.now(timezone.utc).isoformat()
        _CACHE[key] = (time.monotonic(), deepcopy(value), as_of)
        return value, as_of
