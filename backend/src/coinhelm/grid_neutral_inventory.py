"""Versioned net inventory pairs: partial lots close without reversing exposure.

Native executions are immutable. Allocation is a derived FIFO ledger, with own
closing-source references preferred. Opposing opening races net before further
work. No order transport is replayed and no saved price/lot is optimized here.
"""
from decimal import Decimal as D
from collections import defaultdict
from uuid import uuid4
from psycopg.types.json import Jsonb

POLICY = 'NEUTRAL_NET_PAIRS_V1'
KEY = '_neutralInventory'
TERMINAL = {'FILLED','CANCELLED','REJECTED'}


def enabled(plan):
    return plan.get('gridType') != 'SHORT' and plan.get('neutralInventoryPolicy') == POLICY


def meta(order):
    return (order.get('proof') or {}).get(KEY) or {}


def closing(order, plan):
    return (enabled(plan) or plan.get('neutralEightRestore') and meta(order).get('restoreEight')) and meta(order).get('role') == 'CLOSING'


def inventory(plan, orders, fills, *, allocations=None):
    """Fold complete exact native execution history into still-open source lots."""
    owned = {str(o['exchange_order_id']):o for o in orders if o.get('exchange_order_id')}
    by_id={str(o['id']):o for o in orders if o.get('id')}
    prices = list(map(D,plan['prices']));center = prices[plan['config']['cellsPerSide']]
    by_time=defaultdict(list)
    for fill in fills.values():by_time[fill.time_ms].append(fill)
    for group in by_time.values():
        if len({f.side for f in group})>1 and (any(f.sequence is None for f in group) or len({f.sequence for f in group})!=len(group)):
            raise ValueError('The order of opposing Neutral fills within one millisecond is unconfirmed.')
    lots=[];matched=D(0)
    for fill in sorted(fills.values(), key=lambda f:(f.time_ms, f.sequence if f.sequence is not None else int(f.execution_id) if f.execution_id.isdigit() else 0, f.execution_id)):
        order=owned[fill.order_id];left=fill.quantity
        source_ids=[str(v['executionId']) for v in meta(order).get('sources',[])]
        source_orders=[];parent=order;seen=set()
        while not source_ids and parent.get('parent_id'):
            key=str(parent['parent_id'])
            if key in seen or key not in by_id:raise ValueError('The Neutral source chain is unconfirmed.')
            seen.add(key);parent=by_id[key]
            if parent['side'].upper()!=fill.side and D(parent.get('executed_quantity') or 0)>0:
                source_orders=[str(parent['exchange_order_id'])];break
        opposite=[lot for lot in lots if lot['side']!=fill.side and lot['quantity']>0]
        opposite.sort(key=lambda lot: (0 if lot['executionId'] in source_ids or lot['orderId'] in source_orders else 1, lot['rank']))
        for lot in opposite:
            used=min(left,lot['quantity']);lot['quantity']-=used;left-=used;matched+=used
            if allocations is not None and used:
                allocations.append(dict(source=lot['fill'],closing=fill,quantity=used))
            if not left:break
        if left:
            if meta(order).get('role')=='CLOSING':
                raise ValueError('The ReduceOnly fill does not match remaining Neutral inventory.')
            price=fill.quote_quantity/fill.quantity
            slot=meta(order).get('slot')
            if slot is None:
                # Legacy migration uses immutable saved intervals, never a new
                # average or a fabricated fill at the center.
                slot=order.get('interval_index')
                if slot is None or (fill.side=='BUY' and price>=center) or (fill.side=='SELL' and price<=center):
                    raise ValueError('The historical Neutral entry cannot be assigned to a side of the center.')
                # An old odd leg may have reversed the net position; select its
                # actual opening boundary rather than its old response slot.
                if order['leg']%2:
                    ix=prices.index(D(order['price']))
                    slot=ix if fill.side=='BUY' else ix-1
            lots.append(dict(executionId=fill.execution_id,orderId=fill.order_id,slot=int(slot),side=fill.side,
                quantity=left,originalQuantity=fill.quantity,price=price,fill=fill,rank=len(lots)))
    lots=[v for v in lots if v['quantity']>0]
    if len({v['side'] for v in lots})>1:raise ValueError('Opposing Neutral inventory is not reconciled.')
    return lots,matched


def proposal(plan, lots, fees, maker):
    """Only held sources may close; opposite openings wait for a flat ledger."""
    prices=list(map(D,plan['prices']));n=plan['config']['cellsPerSide'];q=D(plan['quantity'])
    minimum=D(plan['config'].get('minNetProfitUsdt') or '0')
    groups={};held=defaultdict(lambda:D(0));side=lots[0]['side'] if lots else None
    for lot in lots:
        slot=lot['slot'];qty=lot['quantity'];held[slot]+=qty
        target=prices[slot+1 if lot['side']=='BUY' else slot]
        paid=fees[lot['executionId']]*qty/lot['originalQuantity']
        net=qty*((target-lot['price']) if lot['side']=='BUY' else (lot['price']-target))-paid-qty*target*maker
        if net<minimum*qty/q:
            raise ValueError('The Neutral boundary does not cover costs and the proportional minimum for a cell fraction.')
        close_side='Sell' if lot['side']=='BUY' else 'Buy'
        key=(close_side,target)
        row=groups.setdefault(key,dict(role='CLOSING',side=close_side,price=str(target),quantity=D(0),slot=None,sources=[]))
        row['quantity']+=qty;row['sources'].append(dict(executionId=lot['executionId'],quantity=str(qty)))
    result=list(groups.values())
    for slot in range(n*2):
        buy=slot<n;opening_side='BUY' if buy else 'SELL'
        if side and opening_side!=side:continue
        remaining=max(D(0),q-held[slot])
        if remaining:
            result.append(dict(role='OPENING',side='Buy' if buy else 'Sell',price=str(prices[slot if buy else slot+1]),
                quantity=remaining,slot=slot,sources=[]))
    return result


def source_snapshot(client,run,orders):
    from .grid_cycle_economics import _executions
    from .grid_ledger import Scope
    scope=Scope(run['exchange'],str(run['exchange_connection_id']),str(run['id']),run['symbol'],int(run.get('short_cycle_number') or 0))
    start=int(run['created_at'].timestamp()*1000);end=client._clock_ms()
    history=client.execution_history_window(run['symbol'],start_ms=start,end_ms=end)
    fills,raw=_executions(scope,orders,history,start,end)
    lots,matched=inventory(run['plan'],orders,fills)
    from .exchange.grid_economics import grid_execution_fees
    fees={};remaining_ids={lot['executionId'] for lot in lots}
    if lots:
        own=[r for r in raw if str(r.get('id') if scope.exchange=='BINANCE' else r.get('execId')) in remaining_ids]
        _,_,marks=grid_execution_fees(scope,client,{k:v for k,v in fills.items() if k in remaining_ids},own)
        for lot in lots:
            fill=lot['fill']
            fees[fill.execution_id]=fill.fee if fill.fee_asset=='USDT' else fill.fee*D(marks[fill.fee_asset]['price'])
    return lots,matched,fees


def signature(row):
    return (row['role'],row['side'],D(row['price']),row.get('slot'))


def remaining_sources(order):
    skip=D(order['executed_quantity']);result=[]
    for row in meta(order).get('sources',[]):
        qty=D(row['quantity']);used=min(skip,qty);skip-=used
        if qty>used:result.append(dict(executionId=str(row['executionId']),quantity=str(qty-used)))
    return result


def same(order,wanted):
    info=meta(order)
    if not info or signature({**order,**info})!=signature(wanted):return False
    if D(order['quantity'])-D(order['executed_quantity'])!=wanted['quantity']:return False
    if wanted['role']=='CLOSING':
        norm=lambda rows:sorted((str(v['executionId']),D(v['quantity'])) for v in rows)
        return norm(remaining_sources(order))==norm(wanted['sources'])
    return True


def state(worker,run,status,message,**proof):
    from .grid_neutral import journal
    value=dict(status=status,message=message,**proof)
    with worker.database.connect() as db:
        journal(db,run['id'],'NEUTRAL_INVENTORY',value)
        db.execute('UPDATE neutral_grid_runs SET error_text=%s WHERE id=%s',(message if status!='READY' else None,run['id']))
    return value


def cancel(worker,client,run,order):
    from .grid_neutral import cancel_for_reconciliation,journal
    if order['status']=='WAITING':
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_orders SET status='CANCELLED' WHERE id=%s AND status='WAITING'",(order['id'],))
        return
    if order['status']!='OPEN' or order['cancel_sent']:return
    with worker.database.connect() as db:
        claimed=db.execute("UPDATE neutral_grid_orders SET cancel_sent=true WHERE id=%s AND status='OPEN' AND NOT cancel_sent RETURNING id",(order['id'],)).fetchone()
        if not claimed:return
        journal(db,run['id'],'NEUTRAL_INVENTORY_CANCEL',dict(orderId=str(order['id']),nativeId=str(order['exchange_order_id'])))
    cancel_for_reconciliation(worker,client,run,order,order['exchange_order_id'])


def intent(db,run,row):
    identity=str(uuid4());link='chn'+identity.replace('-','')
    proof={KEY:dict(policy=POLICY,role=row['role'],slot=row['slot'],sources=row['sources'])}
    db.execute("""INSERT INTO neutral_grid_orders(id,run_id,interval_index,leg,attempt,kind,side,price,quantity,order_link_id,status,proof)
        VALUES(%s,%s,NULL,%s,0,'CELL',%s,%s,%s,%s,'WAITING',%s)""",
        (identity,run['id'],int(row['role']=='CLOSING'),row['side'],D(row['price']),row['quantity'],link,Jsonb(proof)))
    from .grid_neutral import journal
    journal(db,run['id'],'NEUTRAL_INVENTORY_INTENT',{**row,'orderId':identity,'quantity':str(row['quantity'])})


def guard_send(worker,client,run,order):
    """Fresh native capacity and economics immediately before the common send."""
    from .grid_neutral import native_position,NeutralFundsPending,fee_facts
    p,signed=native_position(client,run['symbol'])
    opened=client.neutral_open_orders(run['symbol']).get('list')
    if not isinstance(opened,list):raise NeutralFundsPending('Waiting for Neutral orders before submission.')
    with worker.database.connect() as db:
        orders=db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s ORDER BY created_at',(run['id'],)).fetchall()
    if any(o['cancel_sent'] and o['status'] not in TERMINAL for o in orders):raise NeutralFundsPending('Waiting for Neutral cancellation confirmations.')
    ids={str(o['exchange_order_id']) for o in orders if o['exchange_order_id']}
    if any(str(o['orderId']) not in ids for o in opened):raise NeutralFundsPending('An unowned order blocks Neutral.')
    expected=sum((D(o['executed_quantity'])*(1 if o['side']=='Buy' else -1) for o in orders),D(0))
    if signed!=expected:raise NeutralFundsPending('Neutral position changed; awaiting reconciliation.')
    q=D(order['quantity']);info=meta(order);close=info['role']=='CLOSING'
    if close:
        if not signed or (order['side']=='Sell')!=(signed>0):raise NeutralFundsPending('Neutral close is waiting for its position side.')
        if any(o.get('reduceOnly') is not True for o in opened if o['side']==order['side']):
            raise NeutralFundsPending('Opposing Neutral entries have not yet been removed.')
        reserved=sum((D(o.get('leavesQty',o['qty'])) for o in opened if o['side']==order['side']),D(0))
        if reserved+q>abs(signed):raise NeutralFundsPending('Neutral closing quantity exceeds actual remaining inventory.')
    elif signed and (order['side']=='Buy')!=(signed>0):
        raise NeutralFundsPending('The opposing Neutral entry is waiting for a flat position.')
    # Rebuild exact owned costs for every new intent; no old native rate proof
    # authorizes a send after fills or fees change.
    lots,_,fees=source_snapshot(client,run,orders)
    fee=fee_facts(client,run['plan']['config'],run['trading_mode'])
    maker=max(D(fee['makerFeeRate']),D(run['plan']['makerFeeRate']))
    wanted=proposal(run['plan'],lots,fees,maker)
    if not any(same(order,row) for row in wanted):raise NeutralFundsPending('Neutral quantity or source changed before submission.')
    inst=client.instrument_info(run['symbol'])['list'][0];lot=inst['lotSizeFilter'];price=D(order['price'])
    if q%D(lot['qtyStep']) or q<D(lot['minOrderQty']) or price*q<D(lot['minNotionalValue']):
        raise NeutralFundsPending('The Neutral fraction is below the confirmed exchange minimum.')
    if q>min(D(lot['maxOrderQty']),D(lot.get('postOnlyMaxOrderQty') or lot['maxOrderQty'])):
        raise NeutralFundsPending('The Neutral fraction exceeds the exchange order limit.')
    admission=client.neutral_admission(run['symbol'])
    if admission.get('openingAllowed') is not True or admission.get('marginMode')!='ISOLATED_MARGIN' or D(p['leverage'])!=D(run['plan']['leverage']):
        raise NeutralFundsPending('Isolated margin is unconfirmed for Neutral.')
    if not close:
        opening_side='Buy' if order['side']=='Buy' else 'Sell'
        resting=sum((D(o.get('leavesQty',o['qty'])) for o in opened if o['side']==opening_side and not o.get('reduceOnly')),D(0))
        if abs(signed)+resting+q>D(run['plan']['maxPositionQty']):raise NeutralFundsPending('The entry exceeds the Neutral position limit.')
        from .exchange.binance_futures import instrument_blockers
        blockers=instrument_blockers(inst,leverage=D(run['plan']['leverage']),
            notional=D(run['plan']['maxPositionQty'])*max(map(D,run['plan']['prices'])),quantity=q,market=False)
        if blockers:raise NeutralFundsPending(blockers[0])
        from .exchange.grid_margin import neutral_margin_collateral
        rate=max(maker,D(fee['takerFeeRate']),D(run['plan']['takerFeeRate']))
        capital=neutral_margin_collateral(run['exchange'],p) if signed else D(0)
        capital+=sum((D(o.get('leavesQty',o['qty']))*D(o['price'])*(1/D(run['plan']['leverage'])+2*rate) for o in opened if not o.get('reduceOnly')),D(0))
        capital+=price*q*(1/D(run['plan']['leverage'])+2*rate)
        if capital>D(run['plan']['budget']):raise NeutralFundsPending('Neutral entry is waiting for room in the saved budget.')
        # A new ordinary opening must still fund a profitable whole-cell route.
        slot=info['slot'];response=D(run['plan']['prices'][slot+(1 if order['side']=='Buy' else 0)])
        gross=q*((response-price) if order['side']=='Buy' else (price-response))
        if gross-q*(price+response)*rate<D(run['plan']['config'].get('minNetProfitUsdt') or '0')*q/D(run['plan']['quantity']):
            raise NeutralFundsPending('The new Neutral entry does not cover the proportional minimum NET.')


def _supervise(worker,client,run,orders,data):
    from .grid_neutral import send,NeutralFundsPending
    if not enabled(run['plan']):return False
    if run['status'] not in {'STARTING','RUNNING'}:return True
    if run['status']=='STARTING':
        # Existing startup leverage configuration remains in the common path.
        from .grid_neutral import setup
        if not setup(worker,client,run):return True
        with worker.database.connect() as db:db.execute("UPDATE neutral_grid_runs SET status='RUNNING' WHERE id=%s AND status='STARTING'",(run['id'],))
        run={**run,'status':'RUNNING'}
    # Removing unbacked opposite openings does not depend on fee/history
    # availability. A native fill can win this cancel; reconcile it next tick.
    signed=D(data['signedQuantity'])
    unsafe=[o for o in orders if o['kind']=='CELL' and o['status'] not in TERMINAL
        and signed and (o['side']=='Buy')!=(signed>0) and not closing(o,run['plan'])]
    if unsafe:
        for order in unsafe:cancel(worker,client,run,order)
        state(worker,run,'CANCELLING','Removing opposing Neutral entries until the position is flat.');return True
    lots,matched,fees=source_snapshot(client,run,orders)
    signed=sum((v['quantity']*(1 if v['side']=='BUY' else -1) for v in lots),D(0))
    if signed!=D(data['signedQuantity']):raise NeutralFundsPending('Neutral sources do not match the actual position.')
    with worker.database.connect() as db:
        db.execute('UPDATE neutral_grid_runs SET snapshot=snapshot || %s WHERE id=%s',
            (Jsonb(dict(pairs=int(matched//D(run['plan']['quantity'])))),run['id']))
    from .grid_neutral import fee_facts
    fee=fee_facts(client,run['plan']['config'],run['trading_mode'])
    maker=max(D(fee['makerFeeRate']),D(run['plan']['makerFeeRate']))
    wanted=proposal(run['plan'],lots,fees,maker)
    active=[o for o in orders if o['kind']=='CELL' and o['status'] not in TERMINAL]
    if any(o['status'] in {'SENT','UNCERTAIN'} or o['pending_price'] is not None for o in active):
        state(worker,run,'VERIFYING','Reconciling submitted Neutral orders; replay is blocked.');return True
    unmatched=list(wanted);obsolete=[]
    for order in active:
        match=next((row for row in unmatched if same(order,row) and not order['cancel_sent']),None)
        if match:unmatched.remove(match)
        else:obsolete.append(order)
    if obsolete:
        # Retire unbacked opposite orders and all legacy intents before any new
        # exposure. Cancellation may fill: next tick folds that exact history.
        for order in obsolete:cancel(worker,client,run,order)
        state(worker,run,'CANCELLING','Aligning Neutral quantities; awaiting cancellation confirmations.');return True
    if any(o['cancel_sent'] for o in active):return True
    if unmatched:
        with worker.database.connect() as db:
            for row in unmatched:intent(db,run,row)
        return True
    # Ordinary close intents reserve the actual held volume before residual TP
    # supervision runs. Do not let a transient absence during cancel/rebuild
    # create a TP that then starves those very same closing lots.
    from .grid_cycle_tp import supervise as supervise_tp
    if supervise_tp(worker,client,run,orders,data):return True
    waiting=[o for o in active if o['status']=='WAITING']
    waiting.sort(key=lambda o:(not closing(o,run['plan']),abs(D(o['price'])-D(data['markPrice']))))
    for order in waiting:
        book=client.orderbook(run['symbol'],limit=1)
        is_close=closing(order,run['plan'])
        if order['side']=='Buy' and D(order['price'])>=D(book['a'][0][0]) or order['side']=='Sell' and D(order['price'])<=D(book['b'][0][0]):
            if is_close:return True
            continue
        try:send(worker,client,run,order)
        except NeutralFundsPending as exc:
            state(worker,run,'WAITING',str(exc));return True
        if is_close:return True  # Confirm this native close before new entries.
    with worker.database.connect() as db:
        db.execute("UPDATE neutral_grid_runs SET snapshot=snapshot || %s,error_text=NULL WHERE id=%s",(Jsonb(dict(pairs=int(matched//D(run['plan']['quantity'])),neutralInventory=dict(policy=POLICY,signedQuantity=str(signed),closingQuantity=str(abs(signed)),oppositeOpeningsBlocked=bool(signed)))),run['id']))
    return True


def supervise(worker,client,run,orders,data):
    if not enabled(run['plan']):return False
    from .grid_neutral import NeutralFundsPending
    try:return _supervise(worker,client,run,orders,data)
    except (ValueError,NeutralFundsPending) as exc:
        state(worker,run,'WAITING',str(exc))
        return True
