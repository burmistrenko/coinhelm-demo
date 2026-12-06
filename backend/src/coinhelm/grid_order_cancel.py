"""Exact user-selected cancellation, persisted before one send; never replayed."""
import uuid
from psycopg.types.json import Jsonb
from .grid_order_price import target, native_fact
from .grid_extra_buy import num

PENDING=('SUBMITTING','ACCEPTED','UNCERTAIN')
TERMINAL={'Filled','Cancelled','Rejected','Deactivated','PartiallyFilledCanceled'}


def view(row):
    return dict(cancelId=str(row['id']),status=row['status'],symbol=row['symbol'],side=row['side'],
                price=str(row['price']),quantity=str(row['quantity']),message=row['message'],
                nativeOrderId=row['native_order_id'],**row['proof'])


def fact_for(client,symbol,row):
    return native_fact(client,symbol['symbol'],row['native_order_id'],row['order_link_id'],row['side'],row['quantity'])


def quote(worker,client,symbol,native_id,destination="TP",destination_id=None):
    from .grid_buy_trailing import reserves_pending
    from .grid_buy_reentry import pending
    if symbol['status'] not in {'RUNNING','POSITION_ONLY'}:
        raise ValueError('The session is already terminating. Update the list.')
    if reserves_pending(worker.database,symbol) or pending(worker.database,symbol):
        raise ValueError('Wait for confirmation of the BUY transfer.')
    order,pair=target(worker.database,symbol,native_id)
    row=dict(id=uuid.uuid4(),run_id=symbol['run_id'],symbol=symbol['symbol'],
             cycle_number=symbol['cycle_number'],cycle_generation=symbol['cycle_generation'],
             order_id=order['id'] if order else None,pair_id=pair['id'] if pair else None,
             native_order_id=native_id,order_link_id=order['order_link_id'] if order else pair['sell_link_id'],
             side=order['side'] if order else 'Sell',price=order['price'] if order else pair['sell_price'],
             quantity=order['quantity'] if order else pair['sell_quantity'],status='QUOTED',proof={},message='')
    fact=fact_for(client,symbol,row)
    if fact['orderStatus'] not in {'New','PartiallyFilled'} or num(fact['cumExecQty'])>=num(row['quantity']):
        raise ValueError('The order has already been completed or has not been confirmed as open. Update the list.')
    row['price']=num(fact['price'])
    row['proof']=dict(executedQuantity=str(num(fact['cumExecQty'])),remainingQuantity=str(num(row['quantity'])-num(fact['cumExecQty'])))
    from .grid_cancel_destination import prepare
    row['proof'].update(prepare(worker,client,symbol,row,order,pair,fact,destination,destination_id))
    with worker.database.connect() as c:
        c.execute('''INSERT INTO grid_order_cancellations
            (id,run_id,symbol,cycle_number,cycle_generation,order_id,pair_id,native_order_id,
             order_link_id,side,price,quantity,status,proof)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            tuple(row[k] for k in ('id','run_id','symbol','cycle_number','cycle_generation','order_id','pair_id',
                'native_order_id','order_link_id','side','price','quantity','status'))+(Jsonb(row['proof']),))
    return view(row)


def save(db,row,status,message,proof=None):
    row=dict(row,status=status,message=message,proof=proof if proof is not None else row['proof'])
    with db.connect() as c:
        c.execute('UPDATE grid_order_cancellations SET status=%s,message=%s,proof=%s,updated_at=now() WHERE id=%s',
                  (status,message,Jsonb(row['proof']),row['id']))
    return view(row)


def reconcile(worker,client,symbol,row):
    if row['status'] not in PENDING:return view(row)
    db=worker.database
    from .grid_cancel_destination import advance, start
    if row['proof'].get('routePhase') in {'PLANNED','SENT'}:
        return advance(worker,client,symbol,row)
    try:
        fact=fact_for(client,symbol,row)
        filled=num(fact['cumExecQty']);requested=num(row['quantity'])
        if filled<num(row['proof'].get('executedQuantity','0')):raise ValueError('The exchange returned an older cumulative filled quantity; awaiting reconciliation.')
        if fact['orderStatus'] not in TERMINAL:
            return save(db,row,'ACCEPTED','We are waiting for confirmation of cancellation from the exchange.')
        if fact['orderStatus']=='Filled' or filled==requested:
            if filled!=requested:raise ValueError('Full execution is not confirmed by volume.')
            return save(db,row,'SETTLED','The order filled completely before cancellation. Cancellation was not performed; the fill follows the normal rules.',
                        dict(row['proof'],nativeStatus=fact['orderStatus'],executedQuantity=str(filled),remainingQuantity='0'))
        proof=dict(row['proof'],nativeStatus=fact['orderStatus'],executedQuantity=str(filled),remainingQuantity=str(requested-filled))
        if row.get('order_id'):
            with db.connect() as c:
                c.execute("UPDATE grid_orders SET status='CANCELLED',manual_cancelled=true,executed_quantity=%s,updated_at=now() WHERE id=%s AND exchange_order_id=%s",
                          (filled,row['order_id'],row['native_order_id']))
        if row.get('pair_id'):
            # Only this selected current leg is cancelled. No peer ID is sent.
            # Freeze the pair before fallible execution-history reads, so a crash
            # cannot turn a proven cancellation into a replacement order.
            from .grid_lifebuoy_reports import observe,observe_executions
            from .grid_lifebuoy import executions
            from .grid_ledger import Scope
            with db.connect() as c:
                c.execute("UPDATE grid_lifebuoys SET status='STOPPED',stop_requested=true,message=%s,updated_at=now() WHERE id=%s",
                          ('The selected order has been canceled. Executions and unsold volume remain in the position under the overall TP/SL.',row['pair_id']))
                run=c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s',(row['run_id'],)).fetchone()
            side=row['side'].upper()
            observe(db,row['pair_id'],side,fact,filled)
            if filled:
                scope=Scope(client.exchange,str(run['exchange_connection_id']),str(row['run_id']),symbol['symbol'],symbol['cycle_number'])
                observe_executions(db,row['pair_id'],side,fact,executions(client,scope,fact,side,filled))
        if proof.get('destination') and proof['destination']['kind']!='TP':
            return start(worker,client,symbol,row,proof)
        return save(db,row,'DONE','Cancellation confirmed by the exchange. This order’s canceled remainder will not be placed again. Filled quantity is preserved.',proof)
    except Exception as exc:
        with db.connect() as c:
            current=c.execute('SELECT proof FROM grid_order_cancellations WHERE id=%s',(row['id'],)).fetchone()
        return save(db,row,'UNCERTAIN','The result of the cancellation requires reconciliation; Re-sending is prohibited. '+str(exc),
                    current['proof'] if current else row['proof'])


def apply(worker,client,symbol,row):
    if row['status']!='QUOTED':return reconcile(worker,client,symbol,row)
    if symbol['status'] not in {'RUNNING','POSITION_ONLY'}:
        raise ValueError('The session is already terminating. Cancellation not sent.')
    # Target ownership and current pair lifecycle are rechecked under run lock.
    target(worker.database,symbol,row['native_order_id'])
    fact=fact_for(client,symbol,row)
    if fact['orderStatus'] in TERMINAL:
        save(worker.database,row,'SUBMITTING','We check the completed order.')
        return reconcile(worker,client,symbol,dict(row,status='SUBMITTING'))
    if fact['orderStatus'] not in {'New','PartiallyFilled'}:
        raise ValueError('The exchange did not confirm the open order. Cancellation not sent.')
    if num(fact['cumExecQty'])<num(row['proof'].get('executedQuantity','0')):raise ValueError('execution data is out of date. Recalculate the cancellation.')
    from .grid_cancel_destination import validate
    # Fresh fee sourcing on Apply; the saved quote's feeEvidence authorizes nothing.
    apply_fee=validate(worker,client,symbol,row,fact)
    if row['proof'].get('destination',{}).get('kind') in {'MARKET','SELL'}:
        from .grid_cancel_destination import _inventory
        _inventory(worker,client,symbol,num(row['quantity'])-num(fact['cumExecQty']),releasing_native_id=row['native_order_id'])
    with worker.database.connect() as c:
        if apply_fee is None:
            claimed=c.execute("UPDATE grid_order_cancellations SET status='SUBMITTING',message='Submitting cancellation; awaiting exchange confirmation.',updated_at=now() WHERE id=%s AND status='QUOTED' RETURNING *",(row['id'],)).fetchone()
        else:
            # Verified Bybit Demo only: record the fresh pre-cancel provenance beside the quote record.
            claimed=c.execute("UPDATE grid_order_cancellations SET status='SUBMITTING',proof=proof || %s,message='Submitting cancellation; awaiting exchange confirmation.',updated_at=now() WHERE id=%s AND status='QUOTED' RETURNING *",
                              (Jsonb(dict(applyFeeEvidence=apply_fee)),row['id'])).fetchone()
    if not claimed:return view(row)
    rejected=None
    try:
        client.cancel_order(symbol['symbol'],order_id=row['native_order_id'])
    except Exception as exc:
        rejected=exc if getattr(exc,'rejected',False) else None
    result=reconcile(worker,client,symbol,claimed)
    # Definitive native rejection plus exact still-open read permits a fresh
    # user confirmation, but never retries the same durable cancellation.
    if rejected and result['status']=='ACCEPTED':
        return save(worker.database,claimed,'REJECTED','The exchange rejected the cancellation: '+str(rejected))
    return result


def reconcile_pending(worker,client,symbol):
    with worker.database.connect() as c:
        rows=c.execute("SELECT * FROM grid_order_cancellations WHERE run_id=%s AND symbol=%s AND status=ANY(%s) ORDER BY created_at",
                       (symbol['run_id'],symbol['symbol'],list(PENDING))).fetchall()
    return any(reconcile(worker,client,symbol,row)['status'] in PENDING for row in rows)
