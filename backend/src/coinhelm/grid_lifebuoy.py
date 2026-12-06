"""Manually approved independent recovery pairs on a retained isolated LONG.

Caller holds the existing run lock. Margin/BUY reuse the shared additional-BUY
journal and exchange adapters. This module never starts or resumes ordinary Grid.
"""
import time
import uuid
from decimal import Decimal
from psycopg.types.json import Jsonb

from . import grid_extra_buy as extra
from .exchange.bybit import BybitError
from .grid_ledger import Scope, normalize_execution, source_sell_floor, _fees_usdt
from .grid_pair_reads import PairReadOperation, PairReadSnapshot

FINAL = {'DONE', 'STOPPED'}


def configured(symbol, config):
    if symbol['status'] != 'POSITION_ONLY':
        raise ValueError('Lifebuoy is available only for a retained position.')
    reuse=config.get('useExistingMargin',False)
    if type(reuse) is not bool:
        raise ValueError('The option to use existing margin must be explicitly enabled or disabled.')
    config=dict(config)
    reuse_present='useExistingMargin' in config
    config.pop('useExistingMargin',None)
    # Legacy step configs remain immutable for previously accepted sessions.
    legacy = set(config) == {'quantity','step','minimumNet','maxCapitalUsdt'}
    fields = ('quantity','step','minimumNet','maxCapitalUsdt') if legacy else (
        'quantity','buyPrice','sellPrice','minimumNet','maxCapitalUsdt')
    if set(config) != set(fields):
        raise ValueError('Enter the quantity, buy and sell prices, the pair’s minimum net result, and the capital limit.')
    values = {k: extra.num(config[k]) for k in fields}
    if any(values[k] <= 0 for k in fields if k != 'minimumNet'):
        raise ValueError('The quantity, prices and capital limit must be positive.')
    if not legacy and values['sellPrice'] <= values['buyPrice']:
        raise ValueError('The sale price must be higher than the purchase price.')
    saved={k:str(v) for k,v in values.items()}
    if reuse_present:
        saved['useExistingMargin']=reuse
    return dict(symbol, _lifebuoy=saved,
                quantity_per_cell=values['quantity'], min_net_profit_usdt=values['minimumNet'])


def get(database, identity, run_id):
    with database.connect() as c:
        row = c.execute('SELECT * FROM grid_lifebuoys WHERE id=%s AND run_id=%s',
                        (identity, run_id)).fetchone()
    if not row:
        raise ValueError('Lifebuoy not found on the selected account.')
    return row


def view(database, session):
    batch = extra.get_batch(database, session['batch_id'], session['run_id'])
    return dict(sessionId=str(session['id']), status=session['status'],
                buySubmissionStatus=batch['status'], buySubmissionMessage=batch['message'],
                message=session['message'] or batch['message'], quote=batch['quote'],
                rounds=session['rounds'], stopRequested=session['stop_requested'],
                cancelRequested=session.get('cancel_requested',False),
                sellPrice=str(session['sell_price']) if session['sell_price'] is not None else None,
                sellQuantity=str(session['sell_quantity']) if session['sell_quantity'] is not None else None,
                wholePositionNetUsdt=None,
                wholePositionNetStatus='UNKNOWN_FULL_CYCLE_ACCOUNTING_REQUIRED')


def state(database, identity, status, message='', **fields):
    allowed = {'sell_link_id', 'sell_order_id', 'sell_quantity', 'sell_price', 'sell_sent_ms', 'rounds'}
    if not set(fields) <= allowed:
        raise ValueError('Invalid lifebuoy journal fields')
    with database.connect() as c:
        c.execute('UPDATE grid_lifebuoys SET status=%s,message=%s,updated_at=now()'+
                  ''.join(','+k+'=%s' for k in fields)+' WHERE id=%s',
                  (status, message, *[Jsonb(v) if k=='rounds' else v for k,v in fields.items()], identity))


def assert_available(database, symbol, own_id=None):
    with database.connect() as c:
        other = c.execute("""SELECT id FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s
            AND status NOT IN ('QUOTED','DONE','STOPPED','SELL_OPEN','BUY_PENDING') AND (%s::uuid IS NULL OR id<>%s::uuid)""",
            (symbol['run_id'], symbol['symbol'], own_id, own_id)).fetchone()
    if other:
        raise ValueError('The previous pair is still being submitted or reconciled. Confirmed pending BUY orders do not block a new pair; orders with an unknown outcome do.')


def quote(database, client, symbol, config):
    client = PairReadOperation(client)
    scoped = configured(symbol, config)
    assert_available(database, symbol)
    result = extra.create_quote(database, client, scoped, 1)
    plan = result['quote']
    if extra.num(plan['totalUsdt']) > extra.num(config['maxCapitalUsdt']):
        plan['affordable'] = False
        plan['capitalLimitExceeded'] = True
        extra.save_state(database, result['batchId'], 'QUOTED',
                         'The calculation exceeds the specified additional capital limit.', quote=plan)
    identity = str(uuid.uuid4())
    with database.connect() as c:
        c.execute("""INSERT INTO grid_lifebuoys(id,run_id,symbol,cycle_number,cycle_generation,
            batch_id,config,base_quantity) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (identity, *extra.scope(symbol), symbol['cycle_generation'], result['batchId'],
             Jsonb(scoped['_lifebuoy']), plan['size']))
    return view(database, get(database, identity, symbol['run_id']))


def apply(database, client, symbol, identity, assert_live):
    client = PairReadOperation(client)
    session = get(database, identity, symbol['run_id'])
    if session['status'] != 'QUOTED':
        return view(database, session)
    if (str(session['cycle_generation']) != str(symbol['cycle_generation'])
            or session['cycle_number'] != symbol['cycle_number']):
        raise ValueError('The cycle has changed. We need a new calculation of the lifebuoy.')
    scoped = dict(configured(symbol, session['config']),_lifebuoy_own_id=identity)
    assert_available(database, symbol, identity)
    batch = extra.get_batch(database, session['batch_id'], symbol['run_id'])
    if (not batch['quote']['affordable'] or
            extra.num(batch['quote']['totalUsdt']) > extra.num(session['config']['maxCapitalUsdt'])):
        raise ValueError('We need an accessible calculation within the given capital.')
    # Claim this workflow before any financial request. A crash before the
    # shared journal leaves a QUOTED batch, which the worker safely stops.
    with database.connect() as c:
        claimed=c.execute("""UPDATE grid_lifebuoys SET status='STARTING',message='',updated_at=now()
            WHERE id=%s AND status='QUOTED' RETURNING id""",(identity,)).fetchone()
        if not claimed:
            raise ValueError('The launch is already being processed. Update its status.')
        linked=c.execute("""UPDATE grid_run_symbols SET lifebuoy_id=%s
            WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='POSITION_ONLY'
            RETURNING symbol""",(identity,symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchone()
        if not linked:
            raise ValueError('The starting position has changed. A new calculation is needed.')
    try:
        result = extra.apply(database, client, scoped, str(session['batch_id']), assert_live=assert_live)
    except Exception:
        batch = extra.get_batch(database, session['batch_id'], symbol['run_id'])
        state(database, identity, 'QUOTED' if batch['status']=='QUOTED' else 'BUY_PENDING', batch['message'])
        raise
    if result['status']=='QUOTED':
        updated = result['quote']
        if extra.num(updated['totalUsdt']) > extra.num(session['config']['maxCapitalUsdt']):
            updated.update(affordable=False, capitalLimitExceeded=True)
            extra.save_state(database, session['batch_id'], 'QUOTED', 'Capital limit exceeded.', quote=updated)
        state(database, identity, 'QUOTED', 'The calculation has changed. Check it and confirm again.')
    else:
        state(database, identity, 'BUY_PENDING', result['message'])
    return view(database, get(database, identity, symbol['run_id']))


def stop(database, identity, run_id):
    session = get(database, identity, run_id)
    if session['status'] in FINAL:
        return view(database, session)
    with database.connect() as c:
        c.execute('UPDATE grid_lifebuoys SET stop_requested=true,updated_at=now() WHERE id=%s', (identity,))
    if session['status']=='QUOTED':
        state(database, identity, 'STOPPED', 'Calculation canceled; no new orders were sent.')
    return view(database, get(database, identity, run_id))


def cancel(database, identity, run_id):
    session = get(database, identity, run_id)
    if session['status'] in FINAL:
        return view(database, session)
    with database.connect() as c:
        c.execute("""UPDATE grid_lifebuoys SET cancel_requested=true,
            message='Pair cancellation requested. We are waiting for confirmation from the exchange.', updated_at=now()
            WHERE id=%s""", (identity,))
    if session['status']=='QUOTED':
        state(database, identity, 'STOPPED', 'Calculation canceled; no orders were sent.')
    return view(database, get(database, identity, run_id))


def reconcile_cancellation(worker, client, run, symbol, position, session):
    """Cancel exact owned legs only; native terminal reads, never acknowledgements.

    Return False only for a fully sold race, so ordinary completion can record
    actual fees and pair PnL instead of mislabelling a completed pair cancelled.
    """
    db, identity = worker.database, session['id']
    batch = extra.get_batch(db, session['batch_id'], symbol['run_id'])
    if batch['status'] not in extra.TERMINAL and batch['status'] != 'QUOTED':
        if extra.reconcile(db, client, symbol, session['batch_id']):
            return True  # uncertain margin/BUY is never replayed or guessed absent
        batch = extra.get_batch(db, session['batch_id'], symbol['run_id'])
    with db.connect() as c:
        buys = c.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=%s', (session['batch_id'],)).fetchall()
    if len(buys)>1:
        raise ValueError('Cancellation requires a single confirmed purchase of the pair.')
    from .grid_lifebuoy_reports import observe, observe_executions
    scope=Scope(client.exchange,str(run['exchange_connection_id']),str(run['id']),symbol['symbol'],symbol['cycle_number'])
    acquired=Decimal(0)
    terminal={'Filled','Cancelled','Rejected','Deactivated','PartiallyFilledCanceled'}
    buy_fact=None
    if buys:
        buy=buys[0]
        # An extra journal cancelled an unsent intention; no native order exists.
        unsent=(not buy.get('exchange_order_id') and buy['status']=='CANCELLED'
                and batch['status']=='ABORTED')
        if not unsent:
            buy_fact,acquired=exact_order(client,buy)
            observe(db,identity,'BUY',buy_fact,acquired,position.get('size'))
            if buy_fact['orderStatus'] not in terminal:
                client.cancel_order(symbol['symbol'],order_id=str(buy_fact['orderId']))
                return True
            with db.connect() as c:
                c.execute("UPDATE grid_orders SET status=%s,executed_quantity=%s,exchange_order_id=%s,updated_at=now() WHERE id=%s",
                    ('FILLED' if buy_fact['orderStatus']=='Filled' else 'CANCELLED',acquired,str(buy_fact['orderId']),buy['id']))
    sell_fact=None
    sold=Decimal(0)
    if session.get('sell_link_id'):
        sell=dict(symbol=symbol['symbol'],side='Sell',quantity=session['sell_quantity'],
            price=session['sell_price'],order_link_id=session['sell_link_id'],exchange_order_id=session['sell_order_id'])
        fact,sold=exact_order(client,sell)
        if sold>acquired:
            raise ValueError('The volume sold exceeds the confirmed purchase of the pair.')
        observe(db,identity,'SELL',fact,sold)
        if not session.get('sell_order_id'):
            state(db,identity,session['status'],session.get('message',''),sell_order_id=str(fact['orderId']))
            session=dict(session,sell_order_id=str(fact['orderId']))
        if fact['orderStatus'] not in terminal:
            client.cancel_order(symbol['symbol'],order_id=str(fact['orderId']))
            return True
        sell_fact=fact
        if fact['orderStatus']=='Filled' and sold==acquired and acquired>0:
            return False  # regular complete-pair accounting owns this exact race
    elif session['status']=='SELL_SUBMITTING':
        raise ValueError('SELL submission is not confirmed; cancellation awaits a saved exchange order ID.')
    # Fee/execution-history availability cannot prevent cancellation of an exact
    # owned pending leg. Collect full attribution only after terminal order proof.
    if acquired and buy_fact:
        observe_executions(db,identity,'BUY',buy_fact,executions(client,scope,buy_fact,'BUY',acquired))
    if sold and sell_fact:
        observe_executions(db,identity,'SELL',sell_fact,executions(client,scope,sell_fact,'SELL',sold))
    if batch['status']=='QUOTED':
        extra.save_state(db,session['batch_id'],'ABORTED','The pair calculation was canceled without sending BUY.')
    state(db,identity,'STOPPED','The pair’s remaining orders were canceled and reconciled with the exchange. Fills are preserved; unsold quantity and added margin remain in the position under the overall TP/SL. No new buy or market close is submitted.')
    return True


class MissingOrderIdentity(ValueError):
    """Both complete native reads lack this exact historical identity."""


def verified_zero_cancellation(session, buy):
    """Reuse a recorded terminal zero-fill fact, never infer zero from absence."""
    obs=session.get('observation') or {}
    cancelled=(session.get('cancel_requested') is True
               or (session.get('stop_requested') is True and buy.get('manual_cancelled') is True))
    if (session.get('status')!='STOPPED' or not cancelled
            or session.get('sell_order_id') or session.get('sell_link_id')
            or session.get('sell_quantity') not in (None,0,'0')
            or buy.get('status')!='CANCELLED' or buy.get('side')!='Buy'
            or not buy.get('exchange_order_id') or buy.get('executed_quantity') is None
            or str(obs.get('buyOrderId'))!=str(buy['exchange_order_id'])
            or obs.get('buyStatus') not in {'Cancelled','Rejected','Deactivated','PartiallyFilledCanceled'}
            or obs.get('buyExecutions') or obs.get('sellExecutions')):
        return False
    try:
        return (extra.num(buy['executed_quantity'])==0 and extra.num(obs.get('buyQuantity'))==0
                and int(obs.get('buyObservedAtMs',0))>0)
    except (ValueError,TypeError,ArithmeticError):
        return False


def exact_order(client, order):
    rows = client.order_history(order['symbol'], order_link_id=order['order_link_id']).get('list')
    if not isinstance(rows,list):raise ValueError('The order history has not been confirmed.')
    possible=list(rows)
    exact = [r for r in rows if r.get('symbol')==order['symbol'] and r.get('side')==order['side']
             and r.get('orderLinkId')==order['order_link_id']
             and (not order.get('exchange_order_id') or str(r.get('orderId'))==str(order['exchange_order_id']))]
    if not exact:
        # Bybit history can omit a still-open order. Use the same exact native
        # identity checks against its open-order endpoint; never infer a match.
        opened=client.open_orders_for_symbol(order['symbol']).get('list')
        if not isinstance(opened,list):raise ValueError('There is no confirmed list of open orders.')
        possible.extend(opened)
        exact=[r for r in opened
               if r.get('symbol')==order['symbol'] and r.get('side')==order['side']
               and r.get('orderLinkId')==order['order_link_id']
               and (not order.get('exchange_order_id') or str(r.get('orderId'))==str(order['exchange_order_id']))]
    if not exact and not any(str(r.get('orderId'))==str(order.get('exchange_order_id'))
                            or r.get('orderLinkId')==order['order_link_id'] for r in possible):
        raise MissingOrderIdentity('There is no clear confirmation of the Lifebuoy order; repetition is prohibited.')
    if len(exact)!=1:
        raise ValueError('There is no clear confirmation of the Lifebuoy order; repetition is prohibited.')
    fact = exact[0]
    qty, filled = extra.num(fact.get('qty')), extra.num(fact.get('cumExecQty'))
    if (not fact.get('orderId') or qty != extra.num(order['quantity']) or filled>qty
            or extra.num(fact.get('price')) != extra.num(order['price'])
            or fact.get('reduceOnly') is not (order['side']=='Sell')
            or fact.get('timeInForce') not in {'GTX','PostOnly'}):
        raise ValueError('The order quantity, side or PostOnly setting is unconfirmed.')
    return fact, filled


def executions(client, scope, fact, side, expected):
    end = int(fact['updatedTime'])
    result = client.execution_history_window(scope.symbol, start_ms=int(fact['createdTime']), end_ms=end)
    if result.get('historyComplete') is not True:
        raise ValueError('The history of lifebuoy executions is incomplete.')
    unique = {}
    for row in result['list']:
        if str(row.get('orderId')) != str(fact['orderId']):
            continue
        item = normalize_execution(scope, row)
        if item.side != side:
            raise ValueError('The execution side does not match the order.')
        if item.execution_id in unique and unique[item.execution_id] != item:
            raise ValueError('The exchange returned conflicting executions.')
        unique[item.execution_id] = item
    if sum((r.quantity for r in unique.values()), Decimal(0)) != expected:
        raise ValueError('There is no full confirmation of the executed volume.')
    return list(unique.values())


def portfolio(database,client,symbol,*,admission=False):
    """Prove aggregate inventory from the original base and every exact leg.

    A quote's base_quantity includes older pairs, so it cannot be reused as an
    independent source lot once another pair buys or sells. Reconstruct native
    one-way average chronologically; unknown external inventory blocks exposure.
    """
    with database.connect() as c:
        run=c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        sessions=c.execute("""SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s
            AND cycle_generation=%s AND status<>'QUOTED' ORDER BY created_at,id""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchall()
    if not sessions:
        return []
    source_client = client
    prepared_orders = []
    buys_by_batch = {}
    with database.connect() as c:
        buys = c.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=ANY(%s)',
                         ([session['batch_id'] for session in sessions],)).fetchall()
    for buy in buys:
        buys_by_batch.setdefault(str(buy['extra_buy_batch_id']), []).append(buy)
    for session in sessions:
        if admission and str(session['id']) == str(symbol.get('_lifebuoy_own_id') or ''):
            continue
        prepared_orders.extend(buys_by_batch.get(str(session['batch_id']), []))
        if session.get('sell_link_id'):
            prepared_orders.append(dict(symbol=symbol['symbol'], side='Sell', quantity=session['sell_quantity'],
                price=session['sell_price'], order_link_id=session['sell_link_id'], exchange_order_id=session['sell_order_id']))
    client = PairReadSnapshot(client, symbol['symbol'])
    client.prepare(prepared_orders, exact_order, MissingOrderIdentity)
    scope=Scope(client.exchange,str(run['exchange_connection_id']),str(symbol['run_id']),symbol['symbol'],symbol['cycle_number'])
    events=[];owned=[];seen=set();anchors=[];order_ids=set()
    for session in sessions:
        if admission and str(session['id'])==str(symbol.get('_lifebuoy_own_id') or ''):
            continue
        buys=buys_by_batch.get(str(session['batch_id']), [])
        if not buys and session['status']=='STOPPED':
            continue
        if len(buys)!=1:
            raise ValueError('The only purchase of each working pair is not confirmed.')
        buy=buys[0]
        try:bf,acquired=exact_order(client,buy)
        except MissingOrderIdentity as exc:
            if verified_zero_cancellation(session,buy):
                continue  # Exact terminal zero proof adds no inventory or fill events.
            raise ValueError(f"Pair #{str(session['id']).replace('-','')[:8]}: {exc}") from exc
        if str(bf['orderId']) in order_ids:raise ValueError('One BUY is assigned to several pairs; reconciliation is needed.')
        order_ids.add(str(bf['orderId']))
        batch=extra.get_batch(database,session['batch_id'],symbol['run_id'])
        pending_buy=bf['orderStatus'] in {'New','PartiallyFilled'}
        if pending_buy:
            if (session['status']!='BUY_PENDING' or batch['status']!='DONE'
                    or session.get('cancel_requested') or session.get('stop_requested')
                    or not buy.get('exchange_order_id') or session.get('sell_link_id')):
                raise ValueError('The previous BUY is still undergoing reconciliation or cancellation; new launch is prohibited.')
            remaining=extra.num(buy['quantity'])-acquired
            if remaining<=0:raise ValueError('The balance of the previous BUY is not confirmed.')
            owned.append(dict(exchange_order_id=str(bf['orderId']),order_link_id=buy['order_link_id'],
                side='Buy',price=str(bf['price']),remainingQuantity=str(remaining),
                quantity=str(buy['quantity']),filledQuantity=str(acquired)))
        if not pending_buy and bf['orderStatus'] not in {'Filled','Cancelled','Deactivated','Rejected'}:
            raise ValueError('The previous BUY has not yet been completed; wait for it to be executed or canceled.')
        buy_fills=executions(client,scope,bf,'BUY',acquired) if acquired else []
        if buy_fills:
            anchors.append((min(f.time_ms for f in buy_fills),int(bf['createdTime']),
                            extra.num(session['base_quantity']),extra.num(batch['quote']['average'])))
        elif pending_buy:
            # With no fills yet, the saved pre-BUY base must still explain the
            # native position. Never ignore foreign inventory merely because
            # every recovery BUY is resting.
            anchors.append((int(bf['createdTime']),int(bf['createdTime']),
                            extra.num(session['base_quantity']),extra.num(batch['quote']['average'])))
        sold=Decimal(0);sell_fills=[]
        if session.get('sell_link_id'):
            sell=dict(symbol=symbol['symbol'],side='Sell',quantity=session['sell_quantity'],
                      price=session['sell_price'],order_link_id=session['sell_link_id'],exchange_order_id=session['sell_order_id'])
            sf,sold=exact_order(client,sell)
            if str(sf['orderId']) in order_ids:raise ValueError('One SELL is assigned to several pairs; reconciliation is needed.')
            order_ids.add(str(sf['orderId']))
            if sold>acquired:
                raise ValueError('SELL exceeds the pair\'s own acquired volume.')
            sell_fills=executions(client,scope,sf,'SELL',sold) if sold else []
            if sf['orderStatus'] in {'New','PartiallyFilled'}:
                if session['status']!='SELL_OPEN' or not session.get('sell_order_id'):
                    raise ValueError('The working SELL has not yet been confirmed; new BUY is prohibited.')
                owned.append(dict(exchange_order_id=str(sf['orderId']),price=str(sf['price']),
                                  remainingQuantity=str(acquired-sold)))
            elif admission and session['status'] not in FINAL:
                raise ValueError('The previous SELL completes the reconciliation; new BUY is prohibited for now.')
        elif admission and acquired and not pending_buy:
            raise ValueError('For the previous BUY, its own SELL has not yet been confirmed.')
        for f in buy_fills+sell_fills:
            key=(f.order_id,f.execution_id)
            if key in seen:
                raise ValueError('The execution is assigned to more than one pair.')
            seen.add(key);events.append(f)
    if not anchors:
        return owned
    anchors.sort()
    if len(anchors)>1 and anchors[0][:2]==anchors[1][:2]:
        raise ValueError('The first working purchase of the position has not been confirmed.')
    anchor=anchors[0][2:]
    size,average=anchor
    events.sort(key=lambda f:(f.time_ms,f.sequence if f.sequence is not None else 0))
    for left,right in zip(events,events[1:]):
        if (left.time_ms==right.time_ms and left.side!=right.side
                and (left.sequence is None or right.sequence is None or left.sequence==right.sequence)):
            raise ValueError('The BUY/SELL order is ambiguous; reconciliation of the average position is required.')
    for fill in events:
        if fill.side=='BUY':
            average=(size*average+fill.quote_quantity)/(size+fill.quantity)
            size+=fill.quantity
        else:
            size-=fill.quantity
        if size<anchor[0]:
            raise ValueError('Working sales affected the original position volume.')
    instrument=next((i for i in client.instrument_info(symbol['symbol']).get('list',[])
                     if i.get('symbol')==symbol['symbol']),{})
    account_position=next((p for p in client.position(symbol['symbol']).get('list',[])
                           if p.get('symbol')==symbol['symbol']),{})
    tick=extra.num(instrument.get('priceFilter',{}).get('tickSize'))
    if (tick<=0 or extra.num(account_position.get('size',0))!=size
            or abs(extra.num(account_position.get('avgPrice'))-average)>tick):
        raise ValueError('The general position does not coincide with the confirmed working pairs; new BUY/SELL is prohibited.')
    if admission:
        from .grid_downside_protection import grid_open_orders
        grid_open_orders(source_client,symbol,owned)
    return owned


def marks(client, fills):
    assets = {f.fee_asset for f in fills if f.fee} - {'USDT'}
    if assets and (client.exchange != 'BINANCE' or assets != {'BNB'}):
        raise ValueError('There is no confirmed conversion of the fee currency.')
    return {'BNB':client.mark_price('BNBUSDT')['price']} if assets else {}


def sell_target(client, scope, fills, quantity, config, instrument, maker):
    fee_marks = marks(client, fills)
    floor = source_sell_floor(scope, fills[0].order_id, fills, source_quantity=quantity,
        sell_quantity=quantity, minimum_net=config['minimumNet'], maker_rate=maker, fee_marks=fee_marks)
    if 'sellPrice' in config:
        selected=extra.num(config['sellPrice'])
        tick=extra.num(instrument['priceFilter']['tickSize'])
        if selected % tick or selected < floor:
            raise ValueError(f'The selected SELL {selected} price does not cover actual fees and the minimum NET or does not correspond to the exchange step. The price does not change; new BUY is prohibited.')
        return selected
    highest = max(f.quote_quantity/f.quantity for f in fills)
    return extra.ceil(max(floor, highest+extra.num(config['step'])),
                      extra.num(instrument['priceFilter']['tickSize']))


MONITOR_VERSION = 'lifebuoy-monitor-20261105'


def monitor_checkpoint(database, identity, status, message=''):
    import time
    now = int(time.time() * 1000)
    fields = {'monitorStatus': status, 'monitorVersion': MONITOR_VERSION,
              'monitorMessage': message}
    fields['monitorStartedAtMs' if status == 'CHECKING' else 'monitorCheckedAtMs'] = now
    with database.connect() as c:
        c.execute('UPDATE grid_lifebuoys SET observation=observation || %s WHERE id=%s',
                  (Jsonb(fields), identity))


def supervise(worker, client, run, symbol, position):
    database = worker.database
    with database.connect() as c:
        sessions = c.execute("""SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s
            AND status NOT IN ('QUOTED','DONE','STOPPED') ORDER BY created_at""",
            (symbol['run_id'],symbol['symbol'])).fetchall()
    for session in sessions:
        monitor_checkpoint(database, session['id'], 'CHECKING', 'We check the pair with the exchange.')
        try:
            fresh=next((p for p in client.position(symbol['symbol']).get('list',[])
                        if p.get('symbol')==symbol['symbol']),{})
            _supervise(worker,client,run,symbol,fresh,session)
            current = get(database, session['id'], symbol['run_id'])
            blocked = current['status'] == 'BLOCKED'
            monitor_checkpoint(database, session['id'], 'BLOCKED' if blocked else 'ACTIVE',
                               current['message'] if blocked else 'The pair was reconciled by the running bot.')
        except Exception as exc:
            # Preserve uncertain send phases; another pair must still reconcile.
            message = f'Lifebuoy awaiting reconciliation: {exc}'
            with database.connect() as c:
                c.execute('UPDATE grid_lifebuoys SET message=%s,updated_at=now() WHERE id=%s',
                          (message,session['id']))
            monitor_checkpoint(database, session['id'], 'BLOCKED', message)
    with database.connect() as c:
        return bool(c.execute("""SELECT 1 FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s
            AND status NOT IN ('QUOTED','DONE','STOPPED') LIMIT 1""",
            (symbol['run_id'],symbol['symbol'])).fetchone())


def _supervise(worker, client, run, symbol, position, session):
    db, identity = worker.database, session['id']
    if str(session['cycle_generation']) != str(symbol['cycle_generation']) or session['cycle_number']!=symbol['cycle_number']:
        raise ValueError('The cycle has changed; new orders are prohibited.')
    if session.get('cancel_requested'):
        if reconcile_cancellation(worker,client,run,symbol,position,session):
            return
        session=get(db,identity,symbol['run_id'])
    # Existing native SELLs may carry an explicitly edited loss price. Startup
    # profitability validation must not prevent exact fill/cancel reconciliation.
    if session['status'] not in {'SELL_SUBMITTING','SELL_OPEN','BLOCKED'}:
        configured(symbol, session['config'])
    batch = extra.get_batch(db,session['batch_id'],symbol['run_id'])
    if session['status']=='STARTING' and batch['status']=='QUOTED':
        state(db,identity,'STOPPED','Launch aborted before Apply. A new calculation is needed.')
        return
    if batch['status'] not in extra.TERMINAL:
        return  # shared margin/BUY reconciliation owns every uncertain send
    with db.connect() as c:
        buys = c.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=%s', (session['batch_id'],)).fetchall()
    if not buys or batch['status']=='ABORTED':
        state(db,identity,'STOPPED',batch['message'] or 'BUY has not been sent. A new calculation is needed.')
        return
    if len(buys)!=1:
        raise ValueError('A lifebuoy requires exactly one confirmed BUY.')
    buy=buys[0]
    fact, acquired=exact_order(client,buy)
    from .grid_lifebuoy_reports import observe, observe_executions, execution_details
    observe(db,identity,'BUY',fact,acquired,position.get('size'))
    buy_terminal=fact['orderStatus'] in {'Filled','Cancelled','Deactivated','Rejected'}
    must_stop = (session['stop_requested'] or extra.num(position.get('size',0))==0
                 or (run['trading_mode']=='LIVE' and not run.get('live_trading_enabled')))
    if must_stop and not buy_terminal:
        client.cancel_order(symbol['symbol'],order_id=str(fact['orderId']))
        return  # cancellation response is not execution proof
    if not buy_terminal:
        return
    if acquired==0:
        state(db,identity,'STOPPED','BUY reached a final state without any fills. A new start must be initiated manually.')
        return
    if fact['orderStatus']=='Filled' and acquired!=extra.num(buy['quantity']):
        raise ValueError('A full BUY fill is not confirmed by quantity.')
    with db.connect() as c:
        c.execute("UPDATE grid_orders SET status=%s,executed_quantity=%s,updated_at=now() WHERE id=%s",
                  ('FILLED' if fact['orderStatus']=='Filled' else 'CANCELLED',acquired,buy['id']))
    scope=Scope(client.exchange,str(run['exchange_connection_id']),str(run['id']),symbol['symbol'],symbol['cycle_number'])
    filled=executions(client,scope,fact,'BUY',acquired)
    observe_executions(db,identity,'BUY',fact,filled)
    if extra.num(position.get('size',0))==0:
        state(db,identity,'STOPPED','The position is closed on the exchange. A new BUY is not created.')
        return
    if position.get('side')!='Buy' or str(position.get('positionIdx'))!='0':
        raise ValueError('The original LONG position is not confirmed.')
    if session['status'] in {'SELL_SUBMITTING','SELL_OPEN','BLOCKED'}:
        sell=dict(symbol=symbol['symbol'],side='Sell',quantity=session['sell_quantity'],
                  price=session['sell_price'],order_link_id=session['sell_link_id'],exchange_order_id=session['sell_order_id'])
        sf,sold=exact_order(client,sell)
        observe(db,identity,'SELL',sf,sold)
        if str(sf['orderId'])!=str(session['sell_order_id']):
            state(db,identity,'SELL_OPEN',sell_order_id=str(sf['orderId']))
        if sf['orderStatus']=='Filled':
            if sold!=acquired:
                raise ValueError('The sale quantity does not exactly match the quantity acquired for the working pair.')
            sold_fills=executions(client,scope,sf,'SELL',sold)
            observe_executions(db,identity,'SELL',sf,sold_fills)
            all_fills=filled+sold_fills; fee_marks=marks(client,all_fills)
            fees={}
            for item in all_fills:
                fees[item.fee_asset]=fees.get(item.fee_asset,Decimal(0))+item.fee
            fee_total=_fees_usdt(fees,fee_marks)
            gross=sum((f.quote_quantity for f in sold_fills),Decimal(0))-sum((f.quote_quantity for f in filled),Decimal(0))
            result=dict(buyOrderId=str(fact['orderId']),sellOrderId=str(sf['orderId']),quantity=str(acquired),
                pairGrossUsdt=str(gross),feeByAsset={a:str(v) for a,v in fees.items()},
                feeMarks=fee_marks,pairNetBeforeFundingUsdt=str(gross-fee_total),fundingUsdt=None,
                feeValuation='CURRENT_BNB_MARK' if fee_marks else 'NATIVE_USDT',nativeRealizedPnlUsdt=None)
            result.update(execution_details(filled,sold_fills))
            try:
                closes=client.closed_pnl_for_symbol(symbol['symbol']).get('list') or []
                native=[r for r in closes if str(r.get('orderId'))==str(sf['orderId'])]
                if len(native)==1:
                    result['nativeRealizedPnlUsdt']=native[0].get('closedPnl')
                    result['nativeGrossPnlUsdt']=native[0].get('grossPnlUsdt')
            except (BybitError,ValueError,KeyError,TypeError):
                pass  # unknown native accounting is never replaced by pair profit
            state(db,identity,'DONE','One BUY → SELL is completed. The next launch is only manual.',rounds=[result])
        elif sf['orderStatus'] in {'Cancelled','Rejected','Deactivated'}:
            state(db,identity,'BLOCKED','SELL canceled or declined. New BUY is prohibited; we need to verify the remaining volume.')
        elif sf['orderStatus'] in {'New','PartiallyFilled'}:
            message='Working SELL confirmed. You can manually calculate a new pair.'
            if session['status']!='SELL_OPEN' or session.get('message')!=message:
                state(db,identity,'SELL_OPEN',message,sell_order_id=str(sf['orderId']))
        return
    # No SELL send until the original base plus this exact acquisition is present.
    fresh=next((p for p in client.position(symbol['symbol']).get('list',[]) if p.get('symbol')==symbol['symbol']),{})
    if (fresh.get('side')!='Buy' or str(fresh.get('positionIdx'))!='0'):
        raise ValueError('The volume of the original position has changed. Sale of old volume is prohibited.')
    owned=portfolio(db,client,symbol)
    from .grid_downside_protection import grid_open_orders
    grid_open_orders(client, symbol, owned)  # exact other recovery SELLs and saved TP/SL
    instrument=next((i for i in client.instrument_info(symbol['symbol']).get('list',[]) if i.get('symbol')==symbol['symbol']),None)
    if not instrument:
        raise ValueError('Exchange filters are not confirmed.')
    lot=instrument['lotSizeFilter']
    if acquired%extra.num(lot['qtyStep']) or acquired<extra.num(lot['minOrderQty']):
        raise ValueError('The acquired share is less than the exchange minimum; remains under TP/SL.')
    # only a database-verified Bybit Demo client reuses the shared ExtraBUY Demo fee
    # facts (existing require_fee policy, max(evidenced, saved) per role). Every other client
    # (Live, Binance, unbound) keeps the exact legacy direct fee_rate read with no new SQL.
    demo_account=extra.verified_bybit_demo_fee_account(db,client,symbol)
    if demo_account is None:
        fee=next((r for r in client.fee_rate(symbol['symbol']).get('list',[]) if r.get('symbol')==symbol['symbol']),None)
        if not fee:
            raise ValueError('There are no confirmed exchange fees.')
        maker=max(extra.num(symbol['maker_fee_rate']),extra.num(fee['makerFeeRate']))
    else:
        if str(run.get('exchange_connection_id'))!=demo_account['id'] or run.get('trading_mode')!='DEMO':
            raise ValueError(extra.FEE_UNCONFIRMED)
        maker,_,sell_fee=extra.demo_fee_facts(db,client,symbol,demo_account,context='VERIFIED_BYBIT_DEMO_LIFEBUOY_SELL')
        # Observational provenance only (merged, never overwrites other keys); it authorizes nothing.
        sell_fee=dict(sell_fee,role='maker',observedAtMs=int(time.time()*1000),authorizesTrading=False)
        with db.connect() as c:
            c.execute('UPDATE grid_lifebuoys SET observation=observation || %s WHERE id=%s',
                      (Jsonb({'sellFeeEvidence':sell_fee}),identity))
    config=dict(session['config'],minimumNet=str(extra.num(session['config']['minimumNet'])*acquired/extra.num(buy['quantity'])))
    price=sell_target(client,scope,filled,acquired,config,instrument,maker)
    book=client.orderbook(symbol['symbol'])
    bid,ask=extra.num(book['b'][0][0]),extra.num(book['a'][0][0])
    if not 0<bid<ask:
        raise ValueError('The spread has not been confirmed.')
    if 'sellPrice' in config:
        if price <= bid:
            raise ValueError('The market has reached the selected SELL price: we are waiting for the opportunity to list PostOnly at this price. The price does not change; there is no new BUY.')
    else:
        price=max(price,ask)
    if price>=extra.num(symbol['take_profit_price']) or acquired*price<extra.num(lot['minNotionalValue']):
        raise ValueError('There is no room for the active SELL below the saved TP, or exchange filters are not met.')
    link='lfs'+uuid.uuid4().hex
    state(db,identity,'SELL_SUBMITTING','Checking the SELL confirmation; Re-sending is prohibited.',
          sell_link_id=link,sell_quantity=acquired,sell_price=price,sell_sent_ms=int(time.time()*1000))
    try:
        result=client.place_order(symbol=symbol['symbol'],side='Sell',order_type='Limit',quantity=str(acquired),
                                  price=str(price),order_link_id=link,time_in_force='PostOnly',reduce_only=True)
    except BybitError as exc:
        if exc.rejected:
            state(db,identity,'BLOCKED','SELL rejected. The position remains under TP/SL; reconciliation required.')
        return
    if result.get('orderId'):
        state(db,identity,'SELL_OPEN','The active SELL order was placed. No subsequent BUY will be created.',sell_order_id=str(result['orderId']))
