"""Authenticated account/run/cycle-scoped restoration orchestration."""
from uuid import UUID
from . import grid_restoration as restore
from .grid_operations import require_grid_idle
from .grid_worker import GridWorker
from .multi_grid import wait_grid_run_lock


def handle(request, user_id, payload, action, run):
    worker = GridWorker(request.app.state.config); db = worker.database
    if str(payload.get('runId')) != str(run['id']):
        raise ValueError('The session has changed. Update the Grid.')
    symbol = str(payload.get('symbol', '')).strip().upper()
    generation = UUID(str(payload.get('cycleGeneration')))
    with db.connect() as guard:
        wait_grid_run_lock(guard, run['id'])
        if not guard.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok',
                             ('extra-buy:'+str(run['exchange_connection_id']),)).fetchone()['ok']:
            raise ValueError('Another operation is being performed on the account.')
        with db.connect() as c:
            current_run = c.execute('SELECT * FROM grid_runs WHERE id=%s AND user_id=%s AND exchange_connection_id=%s',
                                    (run['id'], user_id, run['exchange_connection_id'])).fetchone()
            s = c.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s AND cycle_generation=%s',
                          (run['id'], symbol, generation)).fetchone()
            command = c.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND status IN ('PENDING','PROCESSING') LIMIT 1", (run['id'],)).fetchone()
            latest = c.execute('SELECT * FROM grid_restorations WHERE run_id=%s AND symbol=%s AND cycle_generation=%s ORDER BY created_at DESC LIMIT 1',
                               (run['id'], symbol, generation)).fetchone()
        if not s or not current_run:
            raise ValueError('The work cycle has changed. Update the Grid.')
        row = restore.get(db, UUID(str(payload['restoreId'])), s) if payload.get('restoreId') else None
        if action == 'status':
            return dict(latest=restore.view(row or latest) if row or latest else None, defaults=restore.defaults(s))
        if row and action in {'cancel', 'apply'} and row['status'] != 'QUOTED':
            return restore.view(row)
        if current_run['status'] != 'RUNNING' or command or s['status'] != 'POSITION_ONLY':
            raise ValueError('A retained position with no unfinished control commands is required.')
        require_grid_idle(db, user_id, str(run['exchange_connection_id']))
        with worker._client(user_id, connection_id=str(run['exchange_connection_id'])) as client:
            if action == 'inspect':
                p, cancellations = restore.inspect(db, client, s)
                return dict(defaults=restore.defaults(s), position=restore.clean(p), cancellations=cancellations,
                            latest=restore.view(latest) if latest else None)
            if action == 'quote':
                return restore.quote(db, client, s, payload.get('config') or {})
            if action == 'cancel' and row:
                return restore.cancel(db, client, s, row)
            if action == 'apply' and row:
                return restore.apply(worker, client, current_run, s, row)
    raise ValueError('Unknown Grid restore action.')
