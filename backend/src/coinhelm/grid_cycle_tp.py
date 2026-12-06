"""Journaled residual maker TP throughout a signed LONG/SHORT Grid cycle."""
from decimal import Decimal,ROUND_CEILING,ROUND_FLOOR
from psycopg.types.json import Jsonb
from .grid_final_tp import residual_quantity,native_target,native_action
from .grid_ledger import number

TERMINAL={'FILLED','CANCELLED','REJECTED'}


def state(worker,run,status,**facts):
    proof={'status':status,**facts}
    with worker.database.connect() as db:
        db.execute('UPDATE neutral_grid_runs SET cycle_tp_state=%s WHERE id=%s',(Jsonb(proof),run['id']))
    return proof


def cancel(worker,client,run,order):
    from .grid_neutral import journal
    with worker.database.connect() as db:
        claimed=db.execute("UPDATE neutral_grid_orders SET cancel_sent=true WHERE id=%s AND status='OPEN' AND NOT cancel_sent RETURNING id",(order['id'],)).fetchone()
        if not claimed:return
        journal(db,run['id'],'CYCLE_TP_CANCEL_SEND',{'orderId':str(order['id']),'nativeId':str(order['exchange_order_id'])})
    from .grid_neutral import cancel_for_reconciliation
    cancel_for_reconciliation(worker,client,run,order,order['exchange_order_id'])


def supervise(worker,client,run,orders,data):
    from .grid_neutral import intent,journal,entry_enabled,native_position
    from .grid_neutral_protection import observe
    from .grid_short import is_short,next_cycle_allowed
    if not run.get('cycle_native_tp_enabled') or run['status'] not in {'RUNNING','ERROR','POSITION_ONLY'}:
        return False
    if run.get('retained_tp_mode','SOFTWARE')!='SOFTWARE':return False
    old=run.get('cycle_tp_state') or {}
    tps=[o for o in orders if o['kind']=='TP']
    current=next((o for o in tps if o['status'] not in TERMINAL),None)
    closing=old.get('closing',False) or any(o['executed_quantity']>0 for o in tps)
    signed=number(data['signedQuantity'],'position');position=data['position']
    if closing:
        state(worker,run,'FINALIZING',closing=True,orderId=str(current['id']) if current else None)
        # Freeze entries immediately after the first native TP execution.
        cells=[o for o in orders if o['kind']=='CELL' and o['status'] not in TERMINAL]
        for o in cells:
            if o['status']=='WAITING':
                with worker.database.connect() as db:db.execute("UPDATE neutral_grid_orders SET status='CANCELLED' WHERE id=%s AND status='WAITING'",(o['id'],))
            elif o['status']=='OPEN':cancel(worker,client,run,o)
            return True
        if signed==0:
            if current:
                if current['status']=='OPEN':cancel(worker,client,run,current)
                return True
            from .grid_margin_return import neutral_return_pending
            if neutral_return_pending(worker.database,client,run):return True
            restart=is_short(run['plan']) and run['status']=='RUNNING' and not run['stop_when_flat'] and next_cycle_allowed(run)
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_runs SET status=%s,short_restart_requested=%s,protection_trigger=%s,error_text=NULL,short_cycle_closed_at=now(),updated_at=now() WHERE id=%s",
                           ('RESTARTING' if restart else 'STOPPED',restart,Jsonb({'reason':'TAKE_PROFIT','source':'NATIVE_POSTONLY'}),run['id']))
                journal(db,run['id'],'CYCLE_TP_FLAT',{'restart':restart})
            return True
    if not signed:
        if current:
            if current['status']=='OPEN':cancel(worker,client,run,current)
            return True
        state(worker,run,'FLAT');return False
    side='Sell' if signed>0 else 'Buy'
    reserved=[o['quantity']-o['executed_quantity'] for o in orders if o['kind']=='CELL' and o['side']==side and o['status'] not in TERMINAL]
    from .position_partial_close import reservation
    reserved.append(reservation(worker.database,run['exchange_connection_id'],run['symbol']))
    qty=residual_quantity(abs(signed),reserved)
    if is_short(run['plan']) and run['status']=='RUNNING' and not closing:
        qty=min(qty,number(run['plan']['quantity'],'retained lot'))
    entry=next((o['avg_price'] for o in orders if o['kind']=='ENTRY'),None) if is_short(run['plan']) else None
    policy=observe(run,position,signed,number(data['markPrice'],'Mark'),short_entry=entry) or {}
    if policy.get('status')=='UNCONFIRMED':
        state(worker,run,'BLOCKED',message='The exchange has not confirmed the price for TP.',closing=closing);return True
    raw=policy.get('takeProfitPrice')
    if raw is None or qty==0:
        if current:
            state(worker,run,'CANCELLING',closing=closing,orderId=str(current['id']))
            if current['status']=='OPEN':cancel(worker,client,run,current)
            return True
        state(worker,run,'NO_RESIDUAL' if qty==0 else 'OFF',closing=closing);return False
    instrument=next(i for i in client.instrument_info(run['symbol'])['list'] if i['symbol']==run['symbol'])
    book=client.orderbook(run['symbol'],limit=1)
    try:target=native_target(signed,[],raw,instrument,book,reserve_cap=qty)
    except (ValueError,KeyError,ArithmeticError) as exc:
        state(worker,run,'BLOCKED',message=str(exc),closing=closing);return True
    price=target['price'];qty=target['quantity']
    fp=f"{side}:{qty}:{price}:{run['protection_revision']}"
    proof=dict(closing=closing,revision=run['protection_revision'],quantity=str(qty),price=str(price),configuredPrice=str(raw),fingerprint=fp)
    if current:
        proof['orderId']=str(current['id'])
        if current['status']=='OPEN':
            if native_action(target,dict(current,remaining=current['quantity']-current['executed_quantity']),visible=True)=='KEEP':
                state(worker,run,'OPEN',**proof);return closing
            state(worker,run,'CANCELLING',**proof);cancel(worker,client,run,current);return True
        if current['status']=='WAITING':
            fresh,fresh_qty=native_position(client,run['symbol'])
            if fresh_qty!=signed or number(fresh['avgPrice'],'average')!=number(position['avgPrice'],'average'):
                raise RuntimeError('The position has changed before the exchange TP; We are waiting for reconciliation.')
            if current['price']!=price or current['quantity']!=qty:
                state(worker,run,'CANCELLING',**proof)
                with worker.database.connect() as db:db.execute("UPDATE neutral_grid_orders SET status='CANCELLED' WHERE id=%s AND status='WAITING'",(current['id'],))
                return True
            with worker.database.connect() as db:
                claimed=db.execute("UPDATE neutral_grid_orders SET status='SENT' WHERE id=%s AND status='WAITING' RETURNING id",(current['id'],)).fetchone()
                if not claimed:return True
                journal(db,run['id'],'CYCLE_TP_SEND',proof)
                db.execute('UPDATE neutral_grid_runs SET cycle_tp_state=%s WHERE id=%s',(Jsonb({'status':'VERIFYING',**proof}),run['id']))
            try:
                ack=client.place_order(symbol=run['symbol'],side=side,order_type='Limit',quantity=str(qty),price=str(price),order_link_id=current['order_link_id'],time_in_force='PostOnly',reduce_only=True)
            except Exception as exc:
                rejected=getattr(exc,'rejected',False)
                with worker.database.connect() as db:
                    db.execute('UPDATE neutral_grid_orders SET status=%s,proof=%s WHERE id=%s',('REJECTED' if rejected else 'UNCERTAIN',Jsonb({'error':str(exc)}),current['id']))
                state(worker,run,'BLOCKED' if rejected else 'VERIFYING',message=str(exc),**proof)
            else:
                with worker.database.connect() as db:db.execute('UPDATE neutral_grid_orders SET exchange_order_id=%s WHERE id=%s',(ack.get('orderId'),current['id']))
            return True
        state(worker,run,'VERIFYING',**proof);return True
    if old.get('status')=='BLOCKED' and old.get('fingerprint')==fp:return True
    # External cancellation is visible, not silently retried. A journaled replace
    # and a changed authorised TP policy may create a fresh, distinct intent.
    if tps and tps[-1]['status']=='CANCELLED':
        decision=native_action(target,tps[-1],visible=False,
            replacing=old.get('status') in {'CANCELLING','FINALIZING','NO_RESIDUAL','OFF','FLAT'},
            changed=old.get('revision')!=run['protection_revision'])
        if decision=='BLOCK':
            state(worker,run,'BLOCKED',message='Exchange TP was removed outside of the confirmed replacement.',**proof);return True
    with worker.database.connect() as db:
        intent(db,run['id'],None,0,side,price,qty,kind='TP',time_in_force='PostOnly')
        order=db.execute("SELECT id FROM neutral_grid_orders WHERE run_id=%s AND kind='TP' AND status='WAITING'",(run['id'],)).fetchone()
        db.execute('UPDATE neutral_grid_runs SET cycle_tp_state=%s WHERE id=%s',(Jsonb({'status':'PLANNED','orderId':str(order['id']),**proof}),run['id']))
    return True
