"""Account-scoped background history snapshots; incomplete totals stay unknown."""
import threading
import time
from datetime import datetime, timezone

from .exchange.binance_futures import BinanceFuturesError

_LOCK = threading.RLock()
_JOBS = {}
_REFRESH_SECONDS = 30  # Engineering cache interval, never a trading horizon.


def snapshot(identity, client_factory, *, since_ms=None, until_ms=None, history_method="closed_pnl",
             history_scope="BINANCE_AVAILABLE_TRADE_HISTORY", exchange_name="Binance", on_complete=None,
             history_options=None, with_callbacks=True, required_order_ids=None):
    now = time.monotonic()
    with _LOCK:
        job = _JOBS.setdefault(identity, {'running': False, 'finished': None, 'result': None, 'error': None, 'progress': None})
        required=frozenset(str(v) for v in (required_order_ids or []))
        cached={str(r.get('orderId')) for r in (job.get('result') or {}).get('list',[])}
        new_close=(bool(required-cached) and required!=job.get('required')
                   and job.get('retryAfter',_REFRESH_SECONDS)<=_REFRESH_SECONDS)
        if not job['running'] and (new_close or job['finished'] is None or now - job['finished'] >= job.get('retryAfter', _REFRESH_SECONDS)):
            job['required']=required
            job['running'] = True
            job['partial'] = {}
            def partial(rows):
                with _LOCK:
                    for row in rows:
                        job['partial'][(str(row.get('symbol') or ''), str(row.get('orderId') or ''))] = row
            def progress(completed, total):
                with _LOCK: job['progress'] = {'completed': completed, 'total': total}
            def run():
                try:
                    with client_factory() as client:
                        options = {'since_ms': since_ms} if since_ms is not None else {}
                        if until_ms is not None: options['until_ms'] = until_ms
                        options.update(history_options or {})
                        if with_callbacks:
                            options.update(on_progress=progress, on_partial=partial)
                        result = getattr(client, history_method)(**options)
                    if on_complete:
                        on_complete(result["list"])
                    with _LOCK:
                        job['error'] = None
                        job['retryAfter'] = _REFRESH_SECONDS
                        job['result'] = result
                        job['asOf'] = datetime.now(timezone.utc).isoformat()
                except Exception as exc:
                    with _LOCK:
                        job['retryAfter'] = 300 if getattr(exc, 'ret_code', None) == -1003 else _REFRESH_SECONDS
                        job['error'] = f'History {exchange_name} is not verified. The background scan continues.'
                finally:
                    with _LOCK:
                        job['finished'] = time.monotonic()
                        job['running'] = False
            threading.Thread(target=run, name=f'{exchange_name.lower()}-dashboard-history', daemon=True).start()
        if job['result'] is not None:
            return {**job['result'], 'historyStatus': 'REFRESHING' if job['running'] else 'READY',
                    'historyAsOf': job['asOf'], 'historyProgress': job['progress'], 'historyWarning': job['error']}
        return {'list': list(job.get('partial', {}).values()), 'historyStatus': 'LOADING', 'historyProgress': job['progress'],
                'historyScope': history_scope, 'historyWarning': job['error']}
