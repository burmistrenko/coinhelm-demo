"""One account-scoped partial close API for Dashboard, Grid and Calculator."""
from uuid import UUID, uuid4
from fastapi import APIRouter, HTTPException, Request
from psycopg.types.json import Jsonb
from .auth import CurrentUser
from .grid_worker import GridWorker
from .exchange.bybit import BybitError
from .dashboard import ExchangeConnectionError
from . import position_partial_close as closes

router=APIRouter()


@router.post('/positions/partial-close/{action}')
def partial_close(action: str, payload: dict, request: Request, user: CurrentUser):
    from .api import _scoped_profiles
    from .repositories import GridRepository
    if action not in {'quote','apply','status','cancel','history'}:
        raise HTTPException(status_code=404,detail='Action not found.')
    account=_scoped_profiles(request).exchange_connection(str(user['id']))
    if not account:raise HTTPException(status_code=404,detail='Trading account not found.')
    worker=GridWorker(request.app.state.config);db=worker.database
    try:
        if action=='history':
            symbol=str(payload.get('symbol','')).strip().upper()
            with db.connect() as c:
                rows=c.execute('SELECT * FROM position_partial_closes WHERE user_id=%s AND exchange_connection_id=%s AND symbol=%s ORDER BY created_at DESC LIMIT 20',
                    (user['id'],account['id'],symbol)).fetchall()
            return {'items':[closes.public(r) for r in rows]}
        if action=='quote':
            symbol=str(payload.get('symbol','')).strip().upper()
            kind,identity,_,_=closes.owner(db,str(user['id']),str(account['id']),symbol)
        else:
            with db.connect() as c:
                row=c.execute('SELECT * FROM position_partial_closes WHERE id=%s AND user_id=%s AND exchange_connection_id=%s',
                              (UUID(str(payload.get('id'))),user['id'],account['id'])).fetchone()
            if not row:raise ValueError('The transaction was not found on the selected account.')
            symbol=row['symbol'];identity=str(row['owner_id']) if row['owner_id'] else None
        with closes.locked(db,account['id'],identity):
            with worker._client(str(user['id']),connection_id=str(account['id'])) as client:
                if action=='quote':
                    plan=closes.prepare(db,client,str(user['id']),str(account['id']),symbol,
                                        payload.get('quantity'),payload.get('orderType'),payload.get('price'))
                    with db.connect() as c:
                        row=c.execute("""INSERT INTO position_partial_closes(id,user_id,exchange_connection_id,symbol,side,
                            owner_kind,owner_id,owner_revision,order_type,quantity,price,order_link_id,status,proof)
                            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'QUOTED',%s) RETURNING *""",
                            (uuid4(),user['id'],account['id'],symbol,'Sell' if plan['proof']['positionSide']=='Buy' else 'Buy',
                             plan['kind'],plan['identity'],plan['revision'],payload['orderType'],closes.number(payload['quantity']),
                             plan['price'],'chpc'+uuid4().hex[:30],Jsonb(plan['proof']))).fetchone()
                    return closes.public(row)
                with db.connect() as c:
                    row=c.execute('SELECT * FROM position_partial_closes WHERE id=%s',(row['id'],)).fetchone()
                if action=='status':return closes.public(closes.reconcile(db,client,row))
                if action=='apply' and row['status']=='QUOTED':
                    if not GridRepository(db).worker_online():raise ValueError('Trade worker is unavailable. The sale has not been submitted.')
                    with db.connect() as c:
                        active=c.execute('SELECT 1 FROM position_partial_closes WHERE exchange_connection_id=%s AND symbol=%s AND status=ANY(%s)',
                            (account['id'],symbol,list(closes.ACTIVE))).fetchone()
                    if active:raise ValueError('The previous partial closure has not yet been completed.')
                    from .grid_operations import require_grid_idle
                    require_grid_idle(db,str(user['id']),str(account['id']))
                    plan=closes.prepare(db,client,str(user['id']),str(account['id']),symbol,row['quantity'],row['order_type'],row['price'])
                    if (plan['kind'],plan['identity'],plan['revision'])!=(row['owner_kind'],str(row['owner_id']) if row['owner_id'] else None,row['owner_revision']):
                        raise ValueError('The owner or cycle of the position has changed. Calculate again.')
                    if any(plan['proof'][k]!=row['proof'][k] for k in ('positionSide','positionQuantity','averagePrice')):
                        raise ValueError('The position has changed. Calculate again.')
                    with db.connect() as c:
                        row=c.execute("UPDATE position_partial_closes SET status='PREPARING',message='Preparing available quantity and adjusting TP for the remainder. The order has not been submitted.' WHERE id=%s AND status='QUOTED' RETURNING *",(row['id'],)).fetchone()
                    return closes.public(row)
                if action=='cancel':
                    if row['status'] in {'QUOTED','PREPARING'}:
                        return closes.public(closes.save(db,row,'ABORTED','The operation was canceled before sending.'))
                    row=closes.reconcile(db,client,row)
                    if row['status']=='OPEN' and not row['cancel_sent']:
                        with db.connect() as c:
                            claimed=c.execute("UPDATE position_partial_closes SET status='CANCELLING',cancel_sent=true,message='Reconciling cancellation of the unfilled remainder.' WHERE id=%s AND status='OPEN' AND NOT cancel_sent RETURNING *",(row['id'],)).fetchone()
                        if claimed:
                            try:client.cancel_order(symbol,order_id=str(row['exchange_order_id']))
                            except Exception:pass  # Exact history, never a repeated cancellation.
                            row=closes.reconcile(db,client,claimed)
                    return closes.public(row)
                return closes.public(row)
    except (ValueError,ArithmeticError,KeyError,TypeError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except (BybitError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc
