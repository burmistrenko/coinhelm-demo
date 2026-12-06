"""Authenticated account/run scoped orchestration for individual price edits."""
from uuid import UUID
from .grid_worker import GridWorker
from . import grid_order_price as edits
from .grid_operations import require_grid_idle


def handle(request,user_id,payload,action,run):
    worker=GridWorker(request.app.state.config);db=worker.database
    if str(payload.get('runId'))!=str(run['id']):raise ValueError('The session has changed. Update your order list.')
    symbol=str(payload.get('symbol','')).strip().upper()
    with db.connect() as guard:
        guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run['id']),))
        if not guard.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok',('extra-buy:'+str(run['exchange_connection_id']),)).fetchone()['ok']:
            raise ValueError('Another transaction is being processed on the account.')
        with db.connect() as c:
            s=c.execute("""SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s
                AND cycle_generation=%s""",
                (run['id'],symbol,str(UUID(str(payload.get('cycleGeneration')))))).fetchone()
            if not s:raise ValueError('The work cycle has changed. Update the list.')
            row=None
            if payload.get('editId'):
                row=c.execute('SELECT * FROM grid_order_price_edits WHERE id=%s AND run_id=%s AND symbol=%s AND cycle_generation=%s',
                    (UUID(str(payload['editId'])),run['id'],symbol,s['cycle_generation'])).fetchone()
                if not row:raise ValueError('The change was not found on the selected account.')
        with worker._client(user_id,connection_id=str(run['exchange_connection_id'])) as client:
            if row and (action=='status' or row['status']!='QUOTED'):return edits.reconcile(worker,client,s,row)
            with db.connect() as c:
                active=c.execute('SELECT status FROM grid_runs WHERE id=%s AND user_id=%s AND exchange_connection_id=%s',
                    (run['id'],user_id,run['exchange_connection_id'])).fetchone()
                command=c.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND status IN ('PENDING','PROCESSING') LIMIT 1",(run['id'],)).fetchone()
            if not active or active['status']!='RUNNING' or command:
                raise ValueError('The session is starting, stopping or processing a command. Wait for it to finish.')
            require_grid_idle(db,user_id,str(run['exchange_connection_id']))
            demo={}
            if action=='quote' or (action=='apply' and row):
                # only after the owned-run check above. The existing database verification
                # runs only for a client bound to BYBIT DEMO (Live/Binance/unbound: None, no query).
                # Payload fields never enable it; status/reconcile above never reach it.
                demo_fee=edits.manual_demo_fee(db,client,s)
                if demo_fee is not None:
                    if demo_fee.account_id!=str(run['exchange_connection_id']):
                        raise ValueError('The exchange has not confirmed the current account fees.')
                    demo=dict(demo_fee=demo_fee)
            if action=='quote':return edits.quote(worker,client,s,str(payload.get('nativeOrderId','')),payload.get('price'),**demo)
            if action=='apply' and row:return edits.apply(worker,client,s,row,accept_loss=payload.get('acceptLoss') is True,**demo)
    raise ValueError('Unknown price change action.')
