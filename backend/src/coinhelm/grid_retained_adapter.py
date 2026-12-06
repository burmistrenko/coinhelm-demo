"""Ordinary Grid journal adapter for the shared retained native TP rules.

Only journal identity and confirmation storage differ from signed Grid.
Geometry, passive target, residual sizing and replay decisions are shared.
"""
from decimal import Decimal as D
import time
from psycopg.types.json import Jsonb
from .grid_final_tp import native_target,native_action


def authorize_replacement(worker,client,symbol,position,command):
    """A new explicit TP command can supersede absent cancellation intentions.

    This proves current placement capacity, never historical cancellation/fills.
    Unknown sends and newly created intentions remain outside this authorization.
    """
    if not command.get('id') or D(str(symbol.get('take_profit_price') or 0))<=0:return
    with worker.database.connect() as db:
        request=db.execute("SELECT * FROM grid_commands WHERE id=%s AND run_id=%s AND symbol=%s AND command='UPDATE_PROTECTION' AND status='PROCESSING'",
            (command['id'],symbol['run_id'],symbol['symbol'])).fetchone()
        rows=db.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND status NOT IN ('FILLED','FILLED_PNL_PENDING','FILLED_NET_UNCONFIRMED','CANCELLED','REJECTED','DEACTIVATED','POST_ONLY_REPLACED')""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
        competing=db.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND (symbol=%s OR symbol IS NULL) AND id<>%s AND status IN ('PENDING','PROCESSING') LIMIT 1",
            (symbol['run_id'],symbol['symbol'],command['id'])).fetchone()
    if (not request or competing or not rows or request.get('take_profit_price')!=symbol['take_profit_price']
            or str(request['user_id'])!=str(command['user_id'])):return
    if any(o['status']!='CANCEL_REQUESTED' or o['role'] not in {'CELL_SELL','FINAL_CLOSE'}
           or not o.get('exchange_order_id') or not o.get('order_link_id') or o['side']!='Sell'
           or not o['reduce_only'] or o['order_type']!='Limit' or not o['post_only']
           or o['updated_at']>=request['created_at'] for o in rows):return
    from .grid_worker import _size
    if position.get('side')!='Buy' or str(position.get('positionIdx'))!='0' or _size(position)<=0:return
    native=client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(native,list) or native:return
    if _partial_reservation(worker.database,symbol):return
    fresh=next((p for p in client.position(symbol['symbol'])['list'] if p.get('symbol')==symbol['symbol']),None)
    if (not fresh or fresh.get('side')!='Buy' or str(fresh.get('positionIdx'))!='0'
            or _size(fresh)!=_size(position) or D(str(fresh['avgPrice']))!=D(str(position['avgPrice']))):return
    proof=dict(commandId=str(request['id']),cycleNumber=symbol['cycle_number'],cycleGeneration=str(symbol['cycle_generation']),
        configuredPrice=str(symbol['take_profit_price']),quantity=str(_size(fresh)),averagePrice=str(fresh['avgPrice']),
        observedAtMs=time.time_ns()//1000000,
        absentCancellations=[dict(id=str(o['id']),nativeId=str(o['exchange_order_id']),link=o['order_link_id']) for o in rows])
    state=dict(symbol.get('native_tp_state') or {},replacementAuthorization=proof)
    with worker.database.connect() as db:
        db.execute('UPDATE grid_run_symbols SET native_tp_state=%s WHERE run_id=%s AND symbol=%s',
            (Jsonb(state),symbol['run_id'],symbol['symbol']))
    symbol['native_tp_state']=state


def supervise(worker,client,symbol,position):
    from .exchange.bybit import BybitError
    from .grid_worker import _size,_remaining_order_quantity,_text
    recovery=(symbol.get('native_tp_state') or {}).get('replacementAuthorization') or {}
    if (recovery.get('cycleNumber')!=symbol['cycle_number'] or recovery.get('cycleGeneration')!=str(symbol.get('cycle_generation'))):recovery={}
    def superseded(order):
        return order.get('status')=='CANCEL_REQUESTED' and any(str(order['id'])==r['id']
            and str(order.get('exchange_order_id'))==r['nativeId'] and order.get('order_link_id')==r['link']
            for r in recovery.get('absentCancellations',[]))
    def save(status,**facts):
        proof={'status':status,**facts,**({'replacementAuthorization':recovery} if recovery else {})}
        with worker.database.connect() as db:
            db.execute('UPDATE grid_run_symbols SET native_tp_state=%s WHERE run_id=%s AND symbol=%s',
                       (Jsonb(proof),symbol['run_id'],symbol['symbol']))
        return proof
    # Exact history, including cancel acknowledgements, precedes any admission.
    worker._sync_symbol_orders(client,symbol)
    with worker.database.connect() as db:
        cells=db.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND role IN ('CELL_BUY','CELL_SELL') AND status NOT IN
            ('FILLED','FILLED_PNL_PENDING','FILLED_NET_UNCONFIRMED','CANCELLED','REJECTED','DEACTIVATED','POST_ONLY_REPLACED')""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
    position=worker._ensure_position_protection(client,symbol,position,include_take_profit=False) if _size(position)>0 else position
    if any(not superseded(o) for o in cells):
        save('WAITING_CELLS');return position
    qty=_size(position);raw=D(str(symbol.get('take_profit_price') or 0));old=symbol.get('native_tp_state') or {}
    native=client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(native,list):raise BybitError('The exchange has not confirmed TP orders for the remaining quantity.')
    if recovery and any(str(o.get('orderId'))==r['nativeId'] or o.get('orderLinkId')==r['link']
                        for o in native for r in recovery.get('absentCancellations',[])):
        save('BLOCKED');raise BybitError('The old order is visible again on the exchange. TP replacement is blocked until reconciliation.')
    current=worker._latest_final_take_profit(symbol)
    if current and superseded(current):current=None
    def matches(o):
        if not current:return False
        if o.get('orderLinkId')!=current['order_link_id']:return False
        return not current.get('exchange_order_id') or str(o.get('orderId'))==str(current['exchange_order_id'])
    found=next((o for o in native if matches(o)),None)
    target=None
    if qty and raw>0:
        instrument=next(i for i in client.instrument_info(symbol['symbol'])['list'] if i['symbol']==symbol['symbol'])
        pending=_partial_reservation(worker.database,symbol)
        target=native_target(qty,[pending],raw,instrument,client.orderbook(symbol['symbol'],limit=1))
    fp=f"{target['side']}:{target['quantity']}:{target['price']}" if target else 'OFF'
    row=dict(current,price=found.get('price'),remaining=_remaining_order_quantity(found),cancel_sent=old.get('status')=='CANCELLING') if found else current
    action=native_action(target,row,visible=found is not None,
        replacing=old.get('status')=='CANCELLING' and str(old.get('orderId'))==str((current or {}).get('id')),
        changed=bool(old.get('fingerprint') and old['fingerprint']!=fp))
    proof=dict(fingerprint=fp,quantity=str(qty),configuredPrice=str(raw),orderId=str(current['id']) if current else None)
    if action=='KEEP':
        if not found.get('reduceOnly') or found.get('timeInForce') not in {'PostOnly','GTX'} or found.get('side')!=target['side']:
            raise BybitError('The exchange has not confirmed the reduce-only PostOnly TP for the remaining quantity.')
        worker._mark_order(str(current['id']),'NEW')
        save('OPEN',price=str(target['price']),**proof);return position
    if action=='CANCEL':
        if old.get('status')=='CANCELLING' and old.get('orderId')==str(current['id']):return position
        save('CANCELLING',**proof)
        worker._mark_order(str(current['id']),'CANCEL_REQUESTED')
        client.cancel_order(symbol['symbol'],order_id=str(found['orderId']))
        return position
    if action=='WAIT':save('CANCELLING' if old.get('status')=='CANCELLING' else 'VERIFYING',**proof);return position
    if action=='BLOCK':
        save('BLOCKED',**proof);raise BybitError('The exchange TP was canceled or rejected. A new confirmed level is required; no retry is submitted.')
    if action=='OFF':save('OFF',**proof);return position
    with worker.database.connect() as db:
        manual=db.execute("SELECT exchange_order_id,order_link_id FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='PARTIAL_CLOSE'",
                          (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
    others=[o for o in native if not any(str(o.get('orderId'))==str(m['exchange_order_id']) and o.get('orderLinkId')==m['order_link_id'] for m in manual)]
    if others:
        save('BLOCKED',**proof);raise BybitError('Other orders prevent you from confirming the full balance under TP.')
    fresh=next((p for p in client.position(symbol['symbol'])['list'] if p['symbol']==symbol['symbol']),None)
    if (fresh is None or fresh.get('side')!='Buy' or _size(fresh)!=qty
            or D(str(fresh.get('avgPrice') or 0))!=D(str(position.get('avgPrice') or 0))):
        save('WAITING_POSITION',**proof);return position
    # Recheck the complete native snapshot immediately before the durable send.
    # A retired intention which reappears, or any other new order, blocks.
    if recovery and client.open_orders_for_symbol(symbol['symbol']).get('list')!=native:
        save('WAITING_POSITION',**proof);return position
    # The single native attempt is durable before calling either adapter.
    link=worker._link(symbol['run_id'],symbol['symbol'],symbol['cycle_number'],'T',None)
    local=worker._record_order(symbol,role='FINAL_CLOSE',side=target['side'],order_type='Limit',quantity=target['quantity'],price=target['price'],
        level_index=None,link_id=link,exchange_order_id=None,reduce_only=True,post_only=True,status='SUBMISSION_UNCERTAIN')
    proof['orderId']=str(local);save('VERIFYING',price=str(target['price']),**proof)
    try:
        ack=client.place_order(symbol=symbol['symbol'],side=target['side'],order_type='Limit',quantity=_text(target['quantity']),price=_text(target['price']),
                              order_link_id=link,time_in_force='PostOnly',reduce_only=True)
    except BybitError as exc:
        if exc.rejected:
            worker._mark_order(local,'REJECTED');save('BLOCKED',price=str(target['price']),**proof)
        raise
    with worker.database.connect() as db:
        db.execute("UPDATE grid_orders SET exchange_order_id=%s,status='SUBMITTED',updated_at=now() WHERE id=%s",
                   (ack.get('orderId'),local))
    return position


def _partial_reservation(database,symbol):
    from .position_reservations import reservation
    with database.connect() as db:
        run=db.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
    return reservation(database,run['exchange_connection_id'],symbol['symbol'])


def finish_flat(worker,client,symbol):
    """A kept native TP ends the cycle; it never starts entry or Market cleanup."""
    if not symbol.get('native_tp_state'):return False
    current=worker._latest_final_take_profit(symbol)
    if not current:return False
    worker._sync_symbol_orders(client,symbol)
    if worker._exchange_status(client,current)!='Filled':return True
    if client.open_orders_for_symbol(symbol['symbol']).get('list'):return True
    from .grid_worker import _close_fact_state
    exact=next((o for o in client.closed_pnl_for_symbol(symbol['symbol']).get('list',[]) if str(o.get('orderId'))==str(current.get('exchange_order_id'))),None)
    status,pnl=_close_fact_state(exact)
    worker._mark_order(str(current['id']),status,pnl)
    with worker.database.connect() as db:
        db.execute("""UPDATE grid_run_symbols SET status='STOPPED',close_method='TAKE_PROFIT',final_close_order_id=%s,
            final_close_pnl_usdt=COALESCE(%s,final_close_pnl_usdt),stopped_at=COALESCE(stopped_at,now()),
            native_tp_state=native_tp_state || '{"status":"FLAT"}'::jsonb,updated_at=now()
            WHERE run_id=%s AND symbol=%s AND status='POSITION_ONLY'""",
            (current.get('exchange_order_id'),pnl,symbol['run_id'],symbol['symbol']))
    return True
