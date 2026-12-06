"""Cross-process native REST budgets. No credentials, query strings or bodies stored.

The SQLite file MUST be on the same local volume for API, worker and tools.
Reservations are committed before signing; no financial snapshot is cached.
"""
from __future__ import annotations

from contextlib import contextmanager
import logging
from functools import wraps
import math
import os
import sqlite3
import time

LOG = logging.getLogger(__name__)
# measure where the seconds go. With COINHELM_REQUEST_TIMING=1 every
# exchange request is logged with its budget wait and its total time (diagnostic only).
import threading
_TIMING = threading.local()


def _timing_on():
    return os.environ.get('COINHELM_REQUEST_TIMING') == '1'


def timing_begin(scope):
    """Diagnostic only: name the work that the following requests belong to (e.g. one grid coin's pass).
    A new scope closes the previous one and logs its total time and request count."""
    if not _timing_on():
        return
    timing_end()
    _TIMING.scope, _TIMING.scope_start, _TIMING.scope_requests = scope, time.monotonic(), 0


def timing_memo_hit(exchange, path, age):
    if _timing_on():
        LOG.warning('exchange_timing_memo scope=%s exchange=%s path=%s age_ms=%d',
                    getattr(_TIMING, 'scope', None) or '-', exchange, path, age * 1000)


def timing_end():
    scope = getattr(_TIMING, 'scope', None)
    if scope is None:
        return
    LOG.warning('exchange_timing_scope scope=%s requests=%d total_ms=%d', scope, _TIMING.scope_requests,
                (time.monotonic() - _TIMING.scope_start) * 1000)
    _TIMING.scope = None


def storage_guard(method):
    @wraps(method)
    def run(*args, **kwargs):
        try: return method(*args, **kwargs)
        except sqlite3.Error:
            from .bybit import BybitError
            # After a write this remains uncertain; callers must reconcile.
            error = BybitError('Shared request counter is unavailable; sending is paused.',
                               retry_after_seconds=2)
            error.not_sent = method.__name__ == 'before'
            raise error from None
    return run


def binance_weight(path, params):
    """Verified costs/conservative ceilings for used routes; unknown routes block."""
    if path in {'/fapi/v1/fundingRate', '/fapi/v1/fundingInfo', '/futures/data/openInterestHist', '/fapi/v1/positionMargin/history', '/sapi/v1/account/apiRestrictions'}: return 1
    if path.endswith('/klines'):
        limit = int((params or {}).get('limit', 500))
        return 1 if limit < 100 else 2 if limit < 500 else 5 if limit <= 1000 else 10
    if path.endswith('/depth'):
        limit = int((params or {}).get('limit', 100))
        return 2 if limit <= 50 else 5 if limit <= 100 else 10 if limit <= 500 else 20
    if path.endswith('/commissionRate'): return 20
    if path.endswith('/feeBurn'): return 30  # GET costs 30; also reserve this ceiling for POST.
    if path.endswith('/income'): return 30
    if path.endswith('/forceOrders'): return 50
    if path.endswith('/userTrades'): return 5
    if path.endswith('/positionRisk'): return 5
    if path.endswith(('/allOrders', '/allAlgoOrders')): return 20
    if path.endswith(('/openOrders', '/openAlgoOrders')): return 40 if not (params or {}).get('symbol') else 5
    if path.endswith(('/ticker/24hr', '/ticker/bookTicker', '/premiumIndex')): return 40 if not (params or {}).get('symbol') else 2
    if path in {'/fapi/v1/exchangeInfo', '/fapi/v1/time', '/api/v3/time'}: return 1
    if path == '/fapi/v1/batchOrders': return 10  # conservative ceiling (Binance: weight 5),
    if path.startswith('/fapi/') and path.rsplit('/', 1)[-1] in {
        'account','accountConfig','balance','positionRisk','commissionRate','symbolConfig',
        'feeBurn','leverageBracket','leverage','marginType','positionMargin','order',
        'algoOrder','allOpenOrders','listenKey',
    }: return 10
    return None


class RequestBudget:
    def __init__(self, filename, *, clock=time.time, sleep=time.sleep):
        self.filename, self.clock, self.sleep = filename, clock, sleep
        self.role = os.environ.get('COINHELM_REQUEST_ROLE', 'app')
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS budget_state (
                  scope TEXT PRIMARY KEY, next_at REAL NOT NULL DEFAULT 0,
                  paused_until REAL NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS budget_events (
                  at REAL, exchange TEXT, method TEXT, path TEXT, weight INTEGER);
                CREATE INDEX IF NOT EXISTS budget_events_at ON budget_events(at);
                CREATE TABLE IF NOT EXISTS budget_roles (exchange TEXT, role TEXT, method TEXT, path TEXT, sent INTEGER DEFAULT 0, PRIMARY KEY(exchange,role,method,path));
                CREATE TABLE IF NOT EXISTS budget_limits (exchange TEXT PRIMARY KEY, weight_limit INTEGER);
                CREATE TABLE IF NOT EXISTS native_order_limits (seconds INTEGER PRIMARY KEY, allowance INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS budget_quota (
                  exchange TEXT, method TEXT, path TEXT, limit_value REAL, remaining REAL,
                  weight_used REAL, order_count_10s REAL, order_count_1m REAL, observed_at REAL,
                  PRIMARY KEY(exchange,method,path));
                CREATE TABLE IF NOT EXISTS budget_counters (
                  exchange TEXT, method TEXT, path TEXT, sent INTEGER DEFAULT 0,
                  responses INTEGER DEFAULT 0, errors INTEGER DEFAULT 0,
                  limited INTEGER DEFAULT 0, deferred INTEGER DEFAULT 0,
                  last_status INTEGER, last_code INTEGER, last_at REAL,
                  PRIMARY KEY(exchange,method,path));
            ''')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.filename, timeout=2, isolation_level=None)
        try:
            db.execute('PRAGMA busy_timeout=2000')
            yield db
        finally: db.close()

    def _counter(self, db, exchange, method, path):
        db.execute('INSERT OR IGNORE INTO budget_counters(exchange,method,path) VALUES (?,?,?)', (exchange, method, path))

    @storage_guard
    def before(self, exchange, method, path, params=None, *, background=False):
        if _timing_on():
            _TIMING.start, _TIMING.key = time.monotonic(), (exchange, method, path)
        try:
            return self._before(exchange, method, path, params, background=background)
        finally:
            if _timing_on():
                _TIMING.ready = time.monotonic()

    def _before(self, exchange, method, path, params=None, *, background=False):
        role = "background" if background else self.role
        execution = self.role == "worker" and not background and method != "CONNECT"
        started = self.clock()
        archive_slot = None
        while True:
            now = self.clock()
            weight = 0 if method == 'CONNECT' else binance_weight(path, params) if exchange == 'BINANCE' else 1
            if weight is None:
                with self.connection() as db:
                    self._counter(db, exchange, method, path)
                    db.execute('UPDATE budget_counters SET deferred=deferred+1 WHERE exchange=? AND method=? AND path=?',(exchange,method,path))
                from .bybit import BybitError
                error = BybitError(f'{exchange}: request cost for {method} {path} is not defined; sending is blocked.')
                error.not_sent = True
                raise error
            # Scopes deliberately combine accounts/hosts for the same exchange.
            # A single UID reached through multiple API keys cannot bypass this.
            scopes = [(exchange, .1 if exchange == 'BINANCE' else .05)]
            if method == 'CONNECT': scopes.append((exchange + ':websocket', 1.0))
            if exchange == 'BYBIT': scopes.append((exchange + ':' + path, .25))
            if exchange == 'BINANCE' and path == '/futures/data/openInterestHist':
                scopes.append(('BINANCE:statistics', .5))
            if exchange == 'BINANCE' and path in {'/fapi/v1/fundingRate', '/fapi/v1/fundingInfo'}:
                scopes.append(('BINANCE:funding', 1.0))
            with self.connection() as db:
                try:
                    db.execute('BEGIN IMMEDIATE')
                    self._counter(db, exchange, method, path)
                    db.execute('DELETE FROM budget_events WHERE at < ?', (now - 300,))
                    if background and archive_slot is None:
                        # Reserve only the archive lane. Later archive readers
                        # cannot repeatedly overtake this request; neither UI
                        # nor execution inherits these future reservations.
                        scope=exchange+':archive-pacing'
                        db.execute('INSERT OR IGNORE INTO budget_state(scope) VALUES (?)',(scope,))
                        archive_slot=max(now,db.execute('SELECT next_at FROM budget_state WHERE scope=?',(scope,)).fetchone()[0])
                        db.execute('UPDATE budget_state SET next_at=? WHERE scope=?',(archive_slot+60*weight/300,scope))
                    until = max(now, archive_slot or now)
                    blocking_pause = False
                    for scope, interval in scopes:
                        db.execute('INSERT OR IGNORE INTO budget_state(scope) VALUES (?)', (scope,))
                        next_at, paused = db.execute('SELECT next_at,paused_until FROM budget_state WHERE scope=?', (scope,)).fetchone()
                        until = max(until, paused if execution else max(next_at, paused))
                        blocking_pause = blocking_pause or paused > now
                    if exchange == 'BINANCE':
                        native = db.execute("SELECT weight_limit FROM budget_limits WHERE exchange='BINANCE'").fetchone()
                        cap = min(1200, native[0]) if native else 1200
                        # Smooth weight consumption instead of creating a minute
                        # of failed/waiting reads after a burst. Other processes
                        # see the next slot before they generate signatures.
                        scopes[0] = (exchange, max(.1, 60 * weight / cap))
                    wait = max(0, until - now)
                    if wait <= .0001:
                        if not execution:
                            for scope, interval in scopes:
                                db.execute('UPDATE budget_state SET next_at=? WHERE scope=?', (now + interval, scope))
                        db.execute('INSERT INTO budget_roles VALUES (?,?,?,?,1) ON CONFLICT(exchange,role,method,path) DO UPDATE SET sent=sent+1', (exchange,role,method,path))
                        db.execute('INSERT INTO budget_events VALUES (?,?,?,?,?)', (now, exchange, method, path, weight))
                        db.execute('UPDATE budget_counters SET sent=sent+1,last_at=? WHERE exchange=? AND method=? AND path=?', (now, exchange, method, path))
                        db.commit()
                        return
                    db.execute('UPDATE budget_counters SET deferred=deferred+1 WHERE exchange=? AND method=? AND path=?', (exchange, method, path))
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            # Never occupy the worker through a long ban, nor reserve far-ahead
            # slots that would starve later reconciliation/protection requests.
            if now - started + wait > 2 and not (method == "GET" and self.role == "app" and (background or not blocking_pause)):
                from .bybit import BybitError
                error = BybitError(f'{exchange}: shared request pause, retrying in {math.ceil(wait)} s.',
                                   retry_after_seconds=wait)
                error.not_sent = True
                raise error
            self.sleep(min(wait, .25))

    @storage_guard
    def observe(self, exchange, method, path, response):
        if _timing_on() and getattr(_TIMING, 'key', None) == (exchange, method, path):
            end = time.monotonic()
            LOG.warning('exchange_timing scope=%s exchange=%s method=%s path=%s wait_ms=%d total_ms=%d',
                        getattr(_TIMING, 'scope', None) or '-', exchange, method, path,
                        (getattr(_TIMING, 'ready', end) - _TIMING.start) * 1000, (end - _TIMING.start) * 1000)
            if getattr(_TIMING, 'scope', None) is not None:
                _TIMING.scope_requests += 1
            _TIMING.key = None
        now = self.clock()
        try: body = response.json()
        except ValueError: body = {}
        body = body if isinstance(body, dict) else {}
        code = body.get('retCode' if exchange == 'BYBIT' else 'code')
        code = code if isinstance(code, int) else None
        status = response.status_code
        headers = response.headers
        limited = status in (418, 429) or code in (-1003, -1015, 10006, 10018)
        ip_ban = exchange == 'BYBIT' and status == 403
        def number(name, default=0):
            try:
                value = float(headers.get(name, default))
                return value if math.isfinite(value) else default
            except (ValueError, TypeError): return default
        pauses = {}
        if limited or ip_ban:
            fallback = 600 if ip_ban else 300 if exchange == 'BINANCE' else 2
            delay = number('Retry-After') or fallback
            if ip_ban: delay = max(600, delay)
            if exchange == 'BYBIT':
                delay = max(delay, number('X-Bapi-Limit-Reset-Timestamp') / 1000 - now)
            pauses[exchange] = now + delay
        if exchange == 'BYBIT' and number('X-Bapi-Limit-Status', -1) == 0:
            pauses[exchange + ':' + path] = max(now + 1.05, number('X-Bapi-Limit-Reset-Timestamp') / 1000)
        if exchange == 'BINANCE':
            with self.connection() as db:
                native = db.execute("SELECT weight_limit FROM budget_limits WHERE exchange='BINANCE'").fetchone()
            # Stored weight_limit is half the native published allowance.
            # Our steady send rate already leaves that headroom. Do not turn
            # reaching the engineering halfway point into a server-wide ban.
            native_cap = native[0] * 2 if native else None
            if native_cap and number('X-MBX-USED-WEIGHT-1M') >= native_cap:
                pauses[exchange] = max(pauses.get(exchange, 0), (int(now // 60) + 1) * 60 + 1)
            with self.connection() as db:
                order_limits=dict(db.execute('SELECT seconds,allowance FROM native_order_limits'))
            for header, seconds in [('X-MBX-ORDER-COUNT-10S', 10), ('X-MBX-ORDER-COUNT-1M', 60)]:
                threshold=order_limits.get(seconds)
                if threshold and number(header) >= threshold:
                    pauses[exchange] = max(pauses.get(exchange, 0), now + seconds + 1)
        error = status >= 400 or (code not in (0, None) if exchange == 'BYBIT' else code is not None and code < 0)
        with self.connection() as db:
            try:
                db.execute('BEGIN IMMEDIATE')
                self._counter(db, exchange, method, path)
                if exchange == 'BINANCE' and path == '/fapi/v1/exchangeInfo':
                    for rule in body.get('rateLimits', []):
                        unit={'SECOND':1,'MINUTE':60}.get(rule.get('interval'))
                        if rule.get('rateLimitType')=='ORDERS' and unit and isinstance(rule.get('limit'),int) and rule['limit']>0:
                            seconds=unit*int(rule.get('intervalNum') or 1)
                            db.execute('INSERT OR REPLACE INTO native_order_limits VALUES (?,?)',(seconds,rule['limit']))
                        if rule.get('rateLimitType') == 'REQUEST_WEIGHT' and rule.get('interval') == 'MINUTE' and rule.get('intervalNum') == 1 and isinstance(rule.get('limit'), int) and rule['limit'] > 0:
                            db.execute('INSERT OR REPLACE INTO budget_limits VALUES (?,?)', (exchange,max(1,rule['limit']//2)))
                db.execute('UPDATE budget_counters SET responses=responses+1,errors=errors+?,limited=limited+?,last_status=?,last_code=?,last_at=? WHERE exchange=? AND method=? AND path=?',
                           (int(error), int(limited or ip_ban), status, code, now, exchange, method, path))
                db.execute('INSERT OR REPLACE INTO budget_quota VALUES (?,?,?,?,?,?,?,?,?)',
                           (exchange, method, path, number('X-Bapi-Limit', -1), number('X-Bapi-Limit-Status', -1),
                            number('X-MBX-USED-WEIGHT-1M', -1), number('X-MBX-ORDER-COUNT-10S', -1),
                            number('X-MBX-ORDER-COUNT-1M', -1), now))
                # A lower native endpoint allowance always tightens our pacing.
                if exchange == 'BYBIT' and number('X-Bapi-Limit') > 0:
                    scope = exchange + ':' + path
                    next_at = now + max(.25, 2 / number('X-Bapi-Limit'))
                    db.execute('INSERT INTO budget_state(scope,next_at) VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET next_at=max(next_at,excluded.next_at)', (scope,next_at))
                for scope, until in pauses.items():
                    db.execute('INSERT INTO budget_state(scope,paused_until) VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET paused_until=max(paused_until,excluded.paused_until)', (scope, until))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        if pauses or error:
            LOG.warning('exchange_request exchange=%s method=%s path=%s http=%s code=%s paused_until=%s', exchange, method, path, status, code, max(pauses.values(), default=0))

    def snapshot(self):
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            return {'counters': [dict(row) for row in db.execute('SELECT * FROM budget_counters ORDER BY exchange,path,method')],
                    'roles': [dict(row) for row in db.execute('SELECT * FROM budget_roles ORDER BY exchange,role,path,method')],
                    'quotas': [dict(row) for row in db.execute('SELECT * FROM budget_quota ORDER BY exchange,path,method')],
                    'recent': [dict(row) for row in db.execute('SELECT exchange,count(*) AS requests,sum(weight) AS weight FROM budget_events WHERE at>? GROUP BY exchange', (self.clock()-60,))],
                    'budgets': [dict(row) for row in db.execute('SELECT * FROM budget_state ORDER BY scope')]}


class NullBudget:
    def before(self, *args, **kwargs): pass
    def observe(self, *args, **kwargs): pass


def budget_for(native_client):
    # Injected transports are offline test doubles; production always owns the
    # HTTP client. Tests exercise RequestBudget explicitly with temporary files.
    if not native_client: return NullBudget()
    return make_budget(os.environ.get('COINHELM_REQUEST_BUDGET', '/tmp/coinhelm-request-budget.sqlite3'))


@storage_guard
def make_budget(filename):
    return RequestBudget(filename)


if __name__ == '__main__':
    import json
    print(json.dumps(budget_for(True).snapshot(), ensure_ascii=False, indent=2))
