"""One memo of exchange reads inside one coin's pass, shared by the Binance and Bybit adapters
(one mechanism on both exchanges, no duplicated reads).

The worker opens a memo per coin (client._pass_memo). An identical read within PASS_MEMO_SECONDS
is answered from it; the coin's settings live SETTINGS_MEMO_SECONDS. An order, cancel or margin
write clears every read except the settings; a settings write clears everything. Polling loops
that wait for the exchange to change use fresh_reads()."""
import copy
import time

PASS_MEMO_SECONDS = 3.0
SETTINGS_MEMO_SECONDS = 60.0


def _key(path, params, signed):
    return (path, tuple(sorted((str(k), str(v)) for k, v in (params or {}).items())), signed)


def read(client, exchange, path, params, signed, fetch, settings_reads):
    memo = getattr(client, '_pass_memo', None)
    if memo is None:
        return fetch()
    key = _key(path, params, signed)
    hit = memo.get(key)
    now = time.monotonic()
    if hit and now - hit[0] <= (SETTINGS_MEMO_SECONDS if path in settings_reads else PASS_MEMO_SECONDS):
        from .request_budget import timing_memo_hit
        timing_memo_hit(exchange, path, now - hit[0])
        return copy.deepcopy(hit[1])
    data = fetch()
    memo[key] = (time.monotonic(), copy.deepcopy(data))
    return data


def written(client, path, settings_reads, settings_writes):
    memo = getattr(client, '_pass_memo', None)
    if memo is None:
        return
    if path in settings_writes:
        memo.clear()
    else:
        for key in [key for key in memo if key[0] not in settings_reads]:
            memo.pop(key, None)


def fresh(client, path, params, signed=True):
    memo = getattr(client, '_pass_memo', None)
    if memo is None:
        return False
    hit = memo.get(_key(path, params, signed))
    return bool(hit) and time.monotonic() - hit[0] <= PASS_MEMO_SECONDS


class fresh_reads:
    """Polling loops that wait for the exchange to change must never see a remembered read."""
    def __init__(self, client):
        self.client, self.saved = client, None

    def __enter__(self):
        self.saved = getattr(self.client, '_pass_memo', None)
        if self.saved is not None:
            self.client._pass_memo = None
        return self.client

    def __exit__(self, *_):
        if self.saved is not None:
            self.saved.clear()  # whatever the loop learned is newer than the memo
            self.client._pass_memo = self.saved
