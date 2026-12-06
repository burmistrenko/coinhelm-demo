"""Explicit retained-position PostOnly exit; one durable intent, no send replay."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from uuid import uuid4
from psycopg.types.json import Jsonb
from .exchange.bybit import BybitError
from .grid_ledger import number

PENDING={'SUBMITTING','ACCEPTED','UNCERTAIN'}
TERMINAL={'FILLED','CANCELLED','REJECTED'}


def public(row):
    return dict(editId=str(row['id']),status=row['status'],price=str(row['price']),quantity=str(row['quantity']),
                orderId=str(row['order_id']) if row.get('order_id') else None,**row['proof'])


def prepared(worker,client,run,price=None,take_profit_pct=None):
    from .grid_neutral import snapshot, require_entry
    from .grid_neutral_protection import observe
    from .grid_neutral_economics import neutral_working_economics
    from .grid_ledger import Scope
    from .grid_short import is_short
    with worker.database.connect() as db:
        account=db.execute('SELECT * FROM exchange_connections WHERE id=%s AND user_id=%s',
                           (run['exchange_connection_id'],run['user_id'])).fetchone()
    require_entry(account)
    from .grid_operations import require_grid_idle
    require_grid_idle(worker.database,str(run['user_id']),str(run['exchange_connection_id']))
    client.assert_neutral_environment(account['trading_mode'])
    if run['status']!='POSITION_ONLY':raise ValueError('Exchange TP is available after confirmed leaving only a position.')
    ready,opened,orders,data=snapshot(worker,client,run)
    if not ready:raise ValueError('Wait for the exact reconciliation of orders and positions.')
    signed=number(data['signedQuantity'],'position');position=data['position']
    if not signed:raise ValueError('There is no longer an open position.')
    average=number(position.get('avgPrice'),'average price')
    if average<=0:raise ValueError('The exchange did not confirm the positive average price of the position.')
    tps=[o for o in orders if o['kind']=='TP' and o['status'] not in TERMINAL]
    if len(tps)>1 or any(o['kind']!='TP' and o['status'] not in TERMINAL for o in orders):
        raise ValueError('Before TP is placed, cancellation of all cell orders and the absence of other pending submissions must be confirmed.')
    existing=tps[0] if tps else None
    if existing and (existing['status']!='OPEN' or existing.get('pending_price') is not None):
        raise ValueError('The previous TP change has not yet been confirmed.')
    if (existing and any(str(o.get('orderId'))!=str(existing['exchange_order_id']) for o in opened)) or (not existing and opened):
        raise ValueError('There is another open order. Reconciliation required.')
    instrument=next((i for i in client.instrument_info(run['symbol'])['list'] if i['symbol']==run['symbol']),None)
    if not instrument:raise ValueError('Exchange filters are not confirmed.')
    tick=number(instrument['priceFilter']['tickSize'],'price tick')
    if tick<=0:raise ValueError('The price step has not been confirmed.')
    requested_pct=None
    if take_profit_pct not in (None,''):
        if price not in (None,''):raise ValueError('Specify TP percentage or price, not both.')
        requested_pct=number(take_profit_pct,'TP percentage')
        if not 0<requested_pct<100:raise ValueError('The TP percentage must be greater than 0 and less than 100.')
        raw=average*(1+(requested_pct/100 if signed>0 else -requested_pct/100))
        price=(raw/tick).to_integral_value(rounding=ROUND_CEILING if signed>0 else ROUND_FLOOR)*tick
    elif price in (None,''):
        if existing:raw=existing['price']
        else:
            entry=next((o['avg_price'] for o in orders if o['kind']=='ENTRY'),None) if is_short(run['plan']) else None
            policy=observe(dict(run,retained_tp_mode='SOFTWARE'),position,signed,number(data['markPrice'],'Mark'),short_entry=entry)
            raw=(policy or {}).get('takeProfitPrice')
        if raw is None:raise ValueError('TP is turned off. Enter your desired exit price.')
        price=(number(raw,'TP price')/tick).to_integral_value(rounding=ROUND_CEILING if signed>0 else ROUND_FLOOR)*tick
    else:
        raw=price;price=number(price,'TP price')
    if price<=0 or price%tick:raise ValueError(f'The TP price must be positive and correspond to the {tick} step.')
    pf=instrument['priceFilter'];lot=instrument['lotSizeFilter'];qty=abs(signed)
    if any(pf.get(k) and number(pf[k],k)>0 and ((price<number(pf[k],k)) if k=='minPrice' else (price>number(pf[k],k))) for k in ('minPrice','maxPrice')):
        raise ValueError('The price exceeds the exchange limits.')
    step=number(lot['qtyStep'],'quantity step')
    maximum=number(lot.get('postOnlyMaxOrderQty') or lot['maxOrderQty'],'quantity limit')
    if step<=0 or qty%step or qty<number(lot['minOrderQty'],'minimum') or qty>maximum or qty*price<number(lot['minNotionalValue'],'minimum order size'):
        raise ValueError('The full position balance does not meet the limit order limits.')
    book=client.orderbook(run['symbol'],limit=1);bid=number(book['b'][0][0],'bid');ask=number(book['a'][0][0],'ask')
    if not 0<bid<ask or (price<=bid if signed>0 else price>=ask):raise ValueError('The price crosses the market. PostOnly cannot be posted; select a pending limit price.')
    from .grid_final_tp import native_target
    target=native_target(signed,[],price,instrument,book)
    price=target['price'];qty=target['quantity']
    try:rates=[r for r in client.fee_rate(run['symbol'])['list'] if r['symbol']==run['symbol']]
    except BybitError:
        if account['trading_mode']!='DEMO':raise
        rates=[]
    if len(rates)==1:maker=number(rates[0]['makerFeeRate'],'maker')
    elif not rates and account['trading_mode']=='DEMO' and run['plan']['feeSource']=='EXPLICIT_DEMO_ASSUMPTION':maker=number(run['plan']['makerFeeRate'],'Demo maker')
    else:raise ValueError('The maker fee has not been confirmed.')
    if not 0<=maker<1:raise ValueError('Incorrect maker fee.')
    scope=Scope(account['exchange'],str(account['id']),str(run['id']),run['symbol'],run['short_cycle_number'])
    evidence=neutral_working_economics(scope,run,orders,client)
    from .grid_neutral import native_position
    after,after_signed=native_position(client,run['symbol'])
    if after_signed!=signed or number(after.get('avgPrice'),'average price')!=average:
        raise ValueError('The position has changed. Calculate again.')
    if evidence.get('totalNetUsdt') is None or evidence.get('feesUsdt') is None or evidence.get('fundingUsdt') is None:
        raise ValueError('fees, funding or cycle outcome have not been confirmed.')
    # Remove current remaining-inventory PnL from the reconciled Mark total.
    # A future resting limit does not require full executable depth right now.
    grid_profit=evidence['totalNetUsdt']-signed*(number(evidence['markPrice'],'Mark')-average)
    if existing and number(existing['quantity'],'volume')-number(existing['executed_quantity'],'filled')!=qty:
        raise ValueError('The remainder of the TP diverges from the position.')
    gross=signed*(price-average);fee=qty*price*maker
    proof=dict(signedQuantity=str(signed),averagePrice=str(average),protectionRevision=run['protection_revision'],
        side='Sell' if signed>0 else 'Buy',requestedPrice=str(raw),tick=str(tick),makerFeeRate=str(maker),
        requestedTakeProfitPct=str(requested_pct) if requested_pct is not None else None,
        effectiveTakeProfitPct=str((price-average)/average*100*(1 if signed>0 else -1)),
        grossUsdt=str(gross),exitFeeUsdt=str(fee),totalNetUsdt=str(grid_profit+gross-fee),
        gridProfitUsdt=str(grid_profit),paidFeesUsdt=str(evidence['feesUsdt']),fundingUsdt=str(evidence['fundingUsdt']),
        observedAtMs=evidence['asOfMs'],existingOrderId=str(existing['id']) if existing else None,
        oldPrice=str(existing['price']) if existing else None,executedQuantity=str(existing['executed_quantity']) if existing else '0')
    return price,qty,proof,existing


def quote(worker,client,run,price=None,take_profit_pct=None):
    target,qty,proof,_=prepared(worker,client,run,price,take_profit_pct)
    with worker.database.connect() as db:
        row=db.execute("INSERT INTO neutral_grid_tp_edits(id,run_id,status,price,quantity,proof) VALUES(%s,%s,'QUOTED',%s,%s,%s) RETURNING *",
            (uuid4(),run['id'],target,qty,Jsonb(proof))).fetchone()
    return public(row)


def reconcile(worker,client,run):
    from .grid_neutral import journal
    if run.get('retained_tp_mode','SOFTWARE')=='SOFTWARE':return run
    with worker.database.connect() as db:
        edits=db.execute("SELECT * FROM neutral_grid_tp_edits WHERE run_id=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN') ORDER BY created_at",(run['id'],)).fetchall()
        for edit in edits:
            order=db.execute('SELECT * FROM neutral_grid_orders WHERE id=%s',(edit['order_id'],)).fetchone()
            if order and order['status'] in {'OPEN','FILLED'} and order.get('exchange_order_id') and number((order.get('proof') or {}).get('price'),'TP price')==edit['price']:
                db.execute("UPDATE neutral_grid_tp_edits SET status='DONE',updated_at=now() WHERE id=%s",(edit['id'],))
                db.execute("UPDATE neutral_grid_runs SET retained_tp_mode='NATIVE' WHERE id=%s",(run['id'],))
                run['retained_tp_mode']='NATIVE'
                journal(db,run['id'],'NATIVE_TP_CONFIRMED',{'orderId':str(order['id']),'price':str(edit['price'])})
            elif order and order['status'] in {'CANCELLED','FILLED'}:
                mode='NATIVE' if order['status']=='FILLED' else 'NATIVE_ERROR'
                db.execute("UPDATE neutral_grid_tp_edits SET status='REJECTED',proof=proof || %s,updated_at=now() WHERE id=%s",
                    (Jsonb({'message':'The order completed before its new price was confirmed. No retry is submitted.'}),edit['id']))
                db.execute('UPDATE neutral_grid_runs SET retained_tp_mode=%s WHERE id=%s',(mode,run['id']))
                run['retained_tp_mode']=mode
            elif order and order['status']=='REJECTED':
                db.execute("UPDATE neutral_grid_tp_edits SET status='REJECTED',updated_at=now() WHERE id=%s",(edit['id'],))
                fallback=edit['proof'].get('previousMode','SOFTWARE')
                db.execute('UPDATE neutral_grid_runs SET retained_tp_mode=%s WHERE id=%s',(fallback,run['id']))
                run['retained_tp_mode']=fallback
        latest=db.execute("SELECT * FROM neutral_grid_orders WHERE run_id=%s AND id=%s AND kind='TP'",(run['id'],run.get('retained_tp_order_id'))).fetchone()
        if run.get('retained_tp_mode')=='NATIVE' and latest and latest['status'] in {'CANCELLED','REJECTED'}:
            db.execute("UPDATE neutral_grid_runs SET retained_tp_mode='NATIVE_ERROR',error_text='Exchange TP has been removed. There is no re-posting or Market exit; check the protection.' WHERE id=%s",(run['id'],))
            run['retained_tp_mode']='NATIVE_ERROR'
    return run


def apply(worker,client,run,edit):
    from .grid_neutral import intent,journal
    if str(edit['run_id'])!=str(run['id']):raise ValueError('The TP calculation refers to a different grid.')
    if edit['status']!='QUOTED':return status(worker,run,edit['id'])
    target,qty,proof,existing=prepared(worker,client,run,edit['price'])
    frozen=edit['proof']
    proof['requestedTakeProfitPct']=frozen.get('requestedTakeProfitPct')
    if any(proof[k]!=frozen.get(k) for k in ('signedQuantity','averagePrice','protectionRevision','existingOrderId','oldPrice','executedQuantity')) or qty!=edit['quantity']:
        raise ValueError('Position, TP or settings have changed. Calculate again.')
    if number(proof['totalNetUsdt'],'NET')<number(frozen['totalNetUsdt'],'NET'):
        raise ValueError('The estimated result has worsened. Confirm the new calculation.')
    if existing and target==existing['price']:
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_tp_edits SET status='DONE',order_id=%s,updated_at=now() WHERE id=%s AND status='QUOTED'",(existing['id'],edit['id']))
        return status(worker,run,edit['id'])
    with worker.database.connect() as db:
        if db.execute("SELECT 1 FROM neutral_grid_tp_edits WHERE run_id=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')",(run['id'],)).fetchone():
            raise ValueError('The previous TP submission still requires reconciliation.')
        if existing:
            order=existing
            db.execute('UPDATE neutral_grid_orders SET pending_price=%s WHERE id=%s',(target,order['id']))
        else:
            intent(db,run['id'],None,0,proof['side'],target,qty,kind='TP',time_in_force='PostOnly')
            order=db.execute("SELECT * FROM neutral_grid_orders WHERE run_id=%s AND kind='TP' AND status='WAITING' ORDER BY created_at DESC LIMIT 1",(run['id'],)).fetchone()
            db.execute("UPDATE neutral_grid_orders SET status='SENT' WHERE id=%s",(order['id'],))
        proof['previousMode']=run.get('retained_tp_mode','SOFTWARE')
        claimed=db.execute("UPDATE neutral_grid_tp_edits SET status='SUBMITTING',order_id=%s,proof=proof || %s,updated_at=now() WHERE id=%s AND status='QUOTED' RETURNING id",
            (order['id'],Jsonb(proof),edit['id'])).fetchone()
        if not claimed:raise ValueError('The TP request has already been sent.')
        db.execute("UPDATE neutral_grid_runs SET retained_tp_mode='PENDING',retained_tp_order_id=%s WHERE id=%s",(order['id'],run['id']))
        journal(db,run['id'],'NATIVE_TP_SEND',{'editId':str(edit['id']),'orderId':str(order['id'])})
    try:
        if existing:client.amend_order(run['symbol'],order_id=str(existing['exchange_order_id']),price=str(target))
        else:client.place_order(symbol=run['symbol'],side=proof['side'],order_type='Limit',quantity=str(qty),price=str(target),order_link_id=order['order_link_id'],time_in_force='PostOnly',reduce_only=True)
    except Exception as exc:
        with worker.database.connect() as db:
            if getattr(exc,'rejected',False) or getattr(exc,'not_sent',False):
                db.execute("UPDATE neutral_grid_tp_edits SET status='REJECTED',updated_at=now() WHERE id=%s",(edit['id'],))
                if existing:db.execute('UPDATE neutral_grid_orders SET pending_price=NULL WHERE id=%s',(order['id'],))
                else:db.execute("UPDATE neutral_grid_orders SET status='REJECTED',proof=%s WHERE id=%s",(Jsonb({'error':str(exc)}),order['id']))
                db.execute('UPDATE neutral_grid_runs SET retained_tp_mode=%s WHERE id=%s',(proof['previousMode'],run['id']))
            else:db.execute("UPDATE neutral_grid_tp_edits SET status='UNCERTAIN',updated_at=now() WHERE id=%s",(edit['id'],))
    else:
        with worker.database.connect() as db:db.execute("UPDATE neutral_grid_tp_edits SET status='ACCEPTED',updated_at=now() WHERE id=%s",(edit['id'],))
    # Native acknowledgement is never treated as confirmation. Worker history
    # discovers a lost create response by the same durable client order link.
    return status(worker,run,edit['id'])


def status(worker,run,identity):
    with worker.database.connect() as db:
        row=db.execute('SELECT * FROM neutral_grid_tp_edits WHERE id=%s AND run_id=%s',(identity,run['id'])).fetchone()
    if not row:raise ValueError('TP calculation not found in the selected grid.')
    return public(row)
