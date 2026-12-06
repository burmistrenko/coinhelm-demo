"""User-chosen destination of the confirmed unsold SELL remainder.

No native send is replayed. A distinct source-owned SELL at the chosen cell's
price preserves source costs; unrelated orders are never enlarged or cancelled.
"""
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from psycopg.types.json import Jsonb
from .grid_extra_buy import num

KINDS = {'TP','SELL','MARKET'}
FINAL = {'Filled','Cancelled','Rejected','Deactivated','PartiallyFilledCanceled'}
MARKER = 'MANUAL_SELL_REDIRECT'
DEMO_FEE_CONTEXT = 'VERIFIED_BYBIT_DEMO_MANUAL_CANCEL_ROUTE'
# provenance label of a successor confirmed from current open Native facts (record only).
OPEN_CONFIRMATION = 'VERIFIED_BYBIT_DEMO_CURRENT_OPEN_ORDER'
OPEN_STATUSES = {'New', 'PartiallyFilled'}


def _demo_fee_account(database, client, symbol):
    """database-verified Bybit Demo account of this run, or None (legacy).

    Reuses the existing verification on EVERY financial validation (quote, Apply before cancel,
    successor plan, pre-send). Live, Binance and unbound clients return None with no query, so
    their fee read stays the exact legacy native call. A contradicted binding raises here, before
    this route's fee read and before any send. Payload keys and saved proof JSON are never read.
    """
    from .grid_extra_buy import verified_bybit_demo_fee_account
    return verified_bybit_demo_fee_account(database, client, symbol)


def _demo_fees(database, client, symbol, account):
    """Existing Demo policy, per role max(evidenced, saved plan); rate limits propagate.

    The per-client fee cache for this symbol is dropped first, so each validation re-sources the
    evidence; an earlier quote/validation can never stand in for a later one.
    """
    from .grid_extra_buy import demo_fee_facts
    cache = vars(client).get('_coinhelm_current_fee')
    if isinstance(cache, dict):
        for key in [k for k in cache if isinstance(k, tuple) and k and k[0] == symbol['symbol']]:
            cache.pop(key, None)
    return demo_fee_facts(database, client, symbol, account, context=DEMO_FEE_CONTEXT)


def _source(db,client,symbol,order,pair):
    if order:
        return order
    with db.connect() as c:
        buys=c.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=%s',(pair['batch_id'],)).fetchall()
    if len(buys)!=1:raise ValueError('The source of the volume of the Lifebuoy pair has not been confirmed.')
    from .grid_order_price import native_fact
    buy=buys[0]
    fact=native_fact(client,symbol['symbol'],buy['exchange_order_id'],buy['order_link_id'],'Buy',buy['quantity'])
    filled=num(fact['cumExecQty'])
    if fact['orderStatus'] not in {'Filled','Cancelled','PartiallyFilledCanceled'} or filled<num(pair['sell_quantity']):
        raise ValueError('The purchase of the rest of the pair has not yet been confirmed by the exchange.')
    return dict(id=None,paired_order_id=buys[0]['id'],level_index=buys[0]['level_index']+1,
                source_fill_quantity=filled,cell_min_net_usdt=num(pair['config']['minimumNet']),
                quantity=pair['sell_quantity'],pairSource=True)


def _positions(client,symbol):
    rows=[p for p in client.position(symbol['symbol']).get('list',[]) if p.get('symbol')==symbol['symbol']
          and p.get('side')=='Buy' and str(p.get('positionIdx'))=='0' and num(p.get('size'))>0]
    if len(rows)!=1:raise ValueError('The only open LONG position is not confirmed.')
    return rows[0]


def _targets(db,client,symbol,native_id):
    with db.connect() as c:
        rows=c.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND role='CELL_SELL' AND status IN ('NEW','SUBMITTED','PARTIALLY_FILLED')
            AND exchange_order_id IS NOT NULL AND exchange_order_id<>%s AND NOT manual_cancelled""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],str(native_id))).fetchall()
    facts=client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(facts,list):raise ValueError('There is no complete list of open orders.')
    result=[]
    for o in rows:
        f=[f for f in facts if str(f.get('orderId'))==str(o['exchange_order_id']) and f.get('orderLinkId')==o['order_link_id']]
        if len(f)!=1:continue
        f=f[0]
        if (f.get('symbol')!=symbol['symbol'] or f.get('side')!='Sell' or f.get('reduceOnly') is not True or f.get('orderType')!='Limit'
            or f.get('timeInForce') not in {'GTX','PostOnly'} or num(f['price'])!=num(o['price'])):continue
        if num(f['qty'])-num(f['cumExecQty'])<=0:continue
        result.append(dict(nativeOrderId=str(o['exchange_order_id']),orderId=str(o['id']),price=str(o['price']),
                           quantity=str(num(f['qty'])-num(f['cumExecQty'])),levelIndex=o['level_index']))
    with db.connect() as c:
        pairs=c.execute("""SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_generation=%s
            AND status='SELL_OPEN' AND NOT cancel_requested AND NOT stop_requested AND sell_order_id<>%s""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'],str(native_id))).fetchall()
    for pair in pairs:
        exact=[f for f in facts if str(f.get('orderId'))==str(pair['sell_order_id']) and f.get('orderLinkId')==pair['sell_link_id']]
        if len(exact)!=1:continue
        f=exact[0]
        if (f.get('symbol')!=symbol['symbol'] or f.get('side')!='Sell' or f.get('reduceOnly') is not True or f.get('orderType')!='Limit'
            or f.get('timeInForce') not in {'GTX','PostOnly'} or num(f['price'])!=num(pair['sell_price'])):continue
        left=num(f['qty'])-num(f['cumExecQty'])
        if left>0:result.append(dict(nativeOrderId=str(f['orderId']),orderId='pair:'+str(pair['id']),
            price=str(pair['sell_price']),quantity=str(left),levelIndex=None))
    return sorted(result,key=lambda r:num(r['price']))


def _filters(client,symbol,quantity,price,market=False):
    rows=client.instrument_info(symbol['symbol']).get('list',[])
    if len(rows)!=1 or rows[0].get('symbol')!=symbol['symbol']:raise ValueError('Coin filters are not confirmed.')
    if not market:
        filters=rows[0]['priceFilter'];tick=num(filters['tickSize'])
        if tick<=0 or price%tick:raise ValueError('The price no longer aligns with the exchange tick size.')
        if filters.get('minPrice') and price<num(filters['minPrice']):raise ValueError('The price is below the exchange minimum.')
        if filters.get('maxPrice') and num(filters['maxPrice'])>0 and price>num(filters['maxPrice']):raise ValueError('The price is above the exchange maximum.')
    lot=rows[0]['lotSizeFilter'];step=num(lot['qtyStep'])
    if step<=0 or quantity<=0 or quantity%step or quantity<num(lot['minOrderQty']):raise ValueError('The balance does not meet the minimum volume or step of the exchange.')
    maximum=lot.get('maxMktOrderQty' if market else 'maxOrderQty')
    if maximum and quantity>num(maximum):raise ValueError('The balance exceeds the exchange\'s maximum order volume.')
    if lot.get('minNotionalValue') and quantity*price<num(lot['minNotionalValue']):raise ValueError('The balance is less than the minimum order amount of the exchange.')
    return rows[0]


def _market_quote(client,symbol,quantity,*,database=None):
    # Without a database (direct legacy caller) or for Live/Binance/unbound: exact legacy read.
    account=None if database is None else _demo_fee_account(database,client,symbol)
    p=_positions(client,symbol)
    if quantity>num(p['size']):raise ValueError('The volume exceeds the current position.')
    book=client.orderbook(symbol['symbol'],limit=50)
    remaining=quantity;value=Decimal(0)
    for price,depth,*_ in book.get('b',[]):
        price,depth=num(price),num(depth)
        if price<=0 or depth<0:raise ValueError('Invalid order book data.')
        take=min(remaining,depth);value+=take*price;remaining-=take
        if remaining==0:break
    if remaining:raise ValueError('There is not enough volume in the order book to estimate the sale of the remainder.')
    vwap=value/quantity;_filters(client,symbol,quantity,vwap,True)
    fee_proof=None
    if account is None:
        rows=[r for r in client.fee_rate(symbol['symbol']).get('list',[]) if r['symbol']==symbol['symbol']]
        if len(rows)!=1:raise ValueError('Exchange fee has not been confirmed.')
        taker=max(num(symbol['taker_fee_rate']),num(rows[0]['takerFeeRate']))
    else:
        _,taker,fee_proof=_demo_fees(database,client,symbol,account)
    average=num(p['avgPrice']);fees=quantity*(average+vwap)*taker
    result=dict(estimatedPrice=str(vwap),estimatedFeesUsdt=str(fees),
                estimatedNetUsdt=str(quantity*(vwap-average)-fees),positionAverage=str(average))
    if fee_proof is not None:
        result['feeEvidence']=fee_proof  # verified Bybit Demo only; legacy output stays key-for-key unchanged
    return result


def _sell_quote(worker,client,symbol,source,target,quantity):
    """Returns (minimum NET, Demo fee proof or None for the legacy path)."""
    from .grid_automation import allowed
    from .grid_shift import unified
    if unified(symbol) and allowed(symbol,'shift'):
        raise ValueError('Turn off auto shift to transfer volume to the selected SELL cell.')
    account=_demo_fee_account(worker.database,client,symbol)  # contradiction refuses before reads
    price=num(target['price']);instrument=_filters(client,symbol,quantity,price)
    book=client.orderbook(symbol['symbol'],limit=1)
    if not 0<num(book['b'][0][0])<num(book['a'][0][0]) or price<=num(book['b'][0][0]):
        raise ValueError('The selected SELL crosses the market. Recalculate after updating cells.')
    if price>=num(symbol['take_profit_price']):raise ValueError('SELL must be below the total TP.')
    # Preserve the original source and its own proportional minimum NET.
    minimum=num(source.get('cell_min_net_usdt') if source.get('cell_min_net_usdt') is not None else symbol['min_net_profit_usdt'])*quantity/num(source['quantity'])
    fee_proof=None
    if account is None:
        rates=[r for r in client.fee_rate(symbol['symbol'])['list'] if r['symbol']==symbol['symbol']]
        if len(rates)!=1:raise ValueError('fees are not confirmed.')
        maker=max(num(symbol['maker_fee_rate']),num(rates[0]['makerFeeRate']))
        taker=max(num(symbol['taker_fee_rate']),num(rates[0]['takerFeeRate']))
    else:
        maker,taker,fee_proof=_demo_fees(worker.database,client,symbol,account)
    pricing=dict(symbol,maker_fee_rate=maker,taker_fee_rate=taker,
                 quantity_per_cell=quantity,min_net_profit_usdt=minimum,
                 adaptive_ladder_enabled=False,_sell_ladder_order_id=source.get('id'))
    if source.get('pairSource'):
        from .grid_lifebuoy import executions, marks
        from .grid_order_price import native_fact
        from .grid_ledger import Scope, source_sell_floor
        with worker.database.connect() as c:
            buy=c.execute('SELECT * FROM grid_orders WHERE id=%s',(source['paired_order_id'],)).fetchone()
            run=c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        fact=native_fact(client,symbol['symbol'],buy['exchange_order_id'],buy['order_link_id'],'Buy',buy['quantity'])
        if fact['orderStatus']!='Filled':raise ValueError('The purchase of the pair has not yet been fully confirmed.')
        scope=Scope(client.exchange,str(run['exchange_connection_id']),str(symbol['run_id']),symbol['symbol'],symbol['cycle_number'])
        fills=executions(client,scope,fact,'BUY',num(buy['quantity']))
        if account is None:
            # Legacy: the exact second native read, as before.
            rates=[r for r in client.fee_rate(symbol['symbol'])['list'] if r['symbol']==symbol['symbol']]
            if len(rates)!=1:raise ValueError('fees are not confirmed.')
            maker=max(num(symbol['maker_fee_rate']),num(rates[0]['makerFeeRate']))
        # Verified Bybit Demo: the same evidence sourced above in this validation (no second read).
        floor=source_sell_floor(scope,fills[0].order_id,fills,source_quantity=buy['quantity'],
            sell_quantity=quantity,minimum_net=minimum,maker_rate=maker,fee_marks=marks(client,fills))
        if price<floor:raise ValueError(f'The price does not cover the pair\'s own BUY cost. Minimum price: {floor}.')
        pending=[o for o in client.open_orders_for_symbol(symbol['symbol'])['list'] if o['side']=='Buy']
        if pending:
            from .exchange.grid_margin import risk_facts
            if account is None:taker=max(num(symbol['taker_fee_rate']),num(rates[0]['takerFeeRate']))
            risk=risk_facts(client,symbol['symbol'],_positions(client,symbol),instrument,taker)
            if price*(1-taker*num(risk['marginMultiplier']))<min(num(o['price']) for o in pending)+num(instrument['priceFilter']['tickSize']):
                raise ValueError('The SELL price violates the protection of pending BUY orders.')
        return minimum,fee_proof
    # The existing worker SELL floor keeps its own require_fee safeguard (not merged or bypassed).
    floor,ok=worker._live_safe_sell_target(client,pricing,price,paired_order_id=source.get('paired_order_id'),
        level_index=source['level_index'],tick_size=instrument['priceFilter']['tickSize'],
        **({'source_fill_quantity':source['source_fill_quantity']} if source.get('source_fill_quantity') is not None else {}))
    if not ok or num(floor)>price:raise ValueError(f'The price of the selected cell does not cover fees and the minimum result of the initial volume. Price from {floor}.')
    return minimum,fee_proof


def prepare(worker,client,symbol,row,order,pair,fact,destination,destination_id):
    if not isinstance(destination,str) or destination not in KINDS:raise ValueError('Select general TP, other SELL or market sell.')
    if row['side']!='Sell':
        if destination!='TP' or destination_id:raise ValueError('Destination selection is only available for SELL.')
        return {}
    quantity=num(row['quantity'])-num(fact['cumExecQty'])
    source=_source(worker.database,client,symbol,order,pair) if destination!='TP' else {}
    targets=_targets(worker.database,client,symbol,row['native_order_id'])
    route=dict(kind=destination,targets=targets,source={k:str(v) if isinstance(v,Decimal) else v for k,v in source.items()
        if k in {'id','paired_order_id','level_index','source_fill_quantity','cell_min_net_usdt','quantity','pairSource'}})
    for k in ('id','paired_order_id'):
        if route['source'].get(k) is not None:route['source'][k]=str(route['source'][k])
    if destination=='SELL':
        target=next((t for t in targets if t['nativeOrderId']==str(destination_id)),None)
        if not target:raise ValueError('The selected SELL cell has already changed or is unavailable.')
        minimum,fee_proof=_sell_quote(worker,client,symbol,source,target,quantity)
        route.update(target=target,minimumNetUsdt=str(minimum))
        if fee_proof is not None:route['feeEvidence']=fee_proof  # verified Bybit Demo only
    if destination=='MARKET':route.update(_market_quote(client,symbol,quantity,database=worker.database))
    return dict(destination=route)


def validate(worker,client,symbol,row,fact):
    """Fresh admission. Returns the fresh Demo fee proof, or None (legacy, TP or nothing left).

    The saved route's feeEvidence is quote provenance only and is never read here.
    """
    route=row['proof'].get('destination')
    if not route or route['kind']=='TP':return None
    quantity=num(row['quantity'])-num(fact['cumExecQty'])
    if quantity<=0:return None
    if route['kind']=='SELL':
        target=next((t for t in _targets(worker.database,client,symbol,row['native_order_id'])
                     if t['nativeOrderId']==route['target']['nativeOrderId']),None)
        if not target or num(target['price'])!=num(route['target']['price']):raise ValueError('Target SELL has changed. Cancellation not sent; calculate again.')
        return _sell_quote(worker,client,symbol,route['source'],target,quantity)[1]
    return _market_quote(client,symbol,quantity,database=worker.database).get('feeEvidence')


def _save(db,row,proof,status='ACCEPTED',message='Cancellation confirmed; We carry over the unsold balance.'):
    from .grid_order_cancel import save
    return save(db,row,status,message,proof)


def _fallback(worker,row,proof,reason):
    proof=dict(proof,routePhase='TP_FALLBACK',routeError=str(reason))
    return _save(worker.database,row,proof,'DONE','order canceled. Transfer failed: '+str(reason)+' The unsold remainder stays under the overall TP/SL; no duplicate sale is submitted.')



def _inventory(worker,client,symbol,quantity,own_id=None,*,releasing_native_id=None):
    with worker.database.connect() as c:
        policy=c.execute('SELECT status,cycle_generation FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                         (symbol['run_id'],symbol['symbol'])).fetchone()
        if not policy or policy['status'] not in {'RUNNING','POSITION_ONLY'} or str(policy['cycle_generation'])!=str(symbol['cycle_generation']):
            raise ValueError('The cycle has already stopped or changed.')
        stopping=c.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND (symbol=%s OR symbol IS NULL) AND status IN ('PENDING','PROCESSING') AND command IN ('STOP_ALL','STOP_SYMBOL','CLOSE_POSITION','KEEP_POSITION','RESTART_SYMBOL') LIMIT 1",
                           (symbol['run_id'],symbol['symbol'])).fetchone()
        if stopping:raise ValueError('Stopping or closing a position has priority.')
        orders=c.execute("SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s",
                         (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
        pairs=c.execute("SELECT sell_order_id,sell_link_id FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND sell_order_id IS NOT NULL",
                        (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchall()
    byid={str(o['exchange_order_id']):o for o in orders if o.get('exchange_order_id')}
    pairids={str(p['sell_order_id']) for p in pairs};seen=set();reserved=Decimal(0);unconfirmed=[]
    native=client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(native,list):raise ValueError('There is no complete list of SELL orders to verify volume.')
    from .grid_downside_protection import grid_open_orders
    owned = orders + [dict(exchange_order_id=p['sell_order_id']) for p in pairs]
    # The same native TP/SL proof used by other exits preserves full-position
    # protection without reserving its full quantity as an independent cell.
    native = grid_open_orders(client, symbol, owned, snapshot=native)
    for f in native:
        if f.get('side')!='Sell':continue
        identity=str(f.get('orderId'));o=byid.get(identity)
        if identity in seen or (not o and identity not in pairids):raise ValueError('Unconfirmed or third-party sales will block the transfer.')
        seen.add(identity)
        if f.get('symbol')!=symbol['symbol'] or f.get('reduceOnly') is not True or (o and f.get('orderLinkId')!=o['order_link_id']):
            raise ValueError('Cannot confirm which strategy the SELL belongs to.')
        left=num(f['qty'])-num(f['cumExecQty'])
        if o and num(f['qty'])!=num(o['quantity']):raise ValueError('The original volume of another sale has changed.')
        if not 0<=left<=num(f['qty']):raise ValueError('Unconfirmed balance of another sale.')
        if o and o['role']=='FINAL_CLOSE':continue
        if identity==str(releasing_native_id):continue
        reserved+=left
    for o in orders:
        if str(o['id'])==str(own_id) or o['role']!='CELL_SELL':continue
        if o['status']=='CANCEL_REQUESTED':
            if not o.get('exchange_order_id') or not o.get('order_link_id') or num(o['quantity'])<=0:
                raise ValueError('The original volume of the pending SELL cancellation has not been confirmed.')
            # A cancel cannot increase the originally journaled order quantity.
            # Reserve its entire original size, even when native history expired.
            # This proves capacity without calling an unknown order cancelled.
            maximum=num(o['quantity'])
            if str(o['exchange_order_id']) in seen:
                f=next(f for f in native if str(f['orderId'])==str(o['exchange_order_id']))
                maximum-=num(f['qty'])-num(f['cumExecQty'])  # already counted above
            reserved+=maximum
            unconfirmed.append(dict(nativeOrderId=str(o['exchange_order_id']),reservedQuantity=str(o['quantity'])))
            continue
        if o['status'] in {'SUBMISSION_UNCERTAIN','MANUAL_ROUTE_PLANNED'}:raise ValueError('Another sale still requires reconciliation.')
        if o['status']=='WAITING_POST_ONLY' and str(o.get('exchange_order_id')) not in seen:
            reserved+=num(o['quantity'])-num(o.get('executed_quantity') or 0)
    size=num(_positions(client,symbol)['size'])
    if reserved+quantity>size:raise ValueError(f'Sale not submitted: position {size}, other SELL reserves {reserved}, selected remainder {quantity}. Reserves include the full quantities of cancellations that are not yet confirmed.')
    return dict(positionQuantity=str(size),reservedQuantity=str(reserved),requestedQuantity=str(quantity),unconfirmedCancellations=unconfirmed)

def _same_cycle(row,symbol):
    if (str(row['run_id'])!=str(symbol['run_id']) or row['symbol']!=symbol['symbol']
        or row['cycle_number']!=symbol['cycle_number'] or str(row['cycle_generation'])!=str(symbol['cycle_generation'])):
        raise ValueError('The original cycle has changed. A new sale is not sent.')


def start(worker,client,symbol,row,proof):
    """After exact terminal cancel. Journal a successor before a single send."""
    route=proof['destination'];quantity=num(proof['remainingQuantity'])
    if route['kind']=='TP':return _save(worker.database,row,proof,'DONE','Cancellation confirmed. The unsold balance remains under the general TP/SL.')
    try:
        _same_cycle(row,symbol)
        planned_fee=validate(worker,client,symbol,dict(row,proof=proof),dict(cumExecQty=proof['executedQuantity']))
        capacity=_inventory(worker,client,symbol,quantity)
        p=_positions(client,symbol)
        if quantity>num(p['size']):raise ValueError('The position has already diminished; a new reconciliation is required.')
    except Exception as exc:return _fallback(worker,row,proof,exc)
    identity=str(uuid4());link='chrc'+str(row['id']).replace('-','')[:27]
    market=route['kind']=='MARKET';source=route['source']
    level=source['level_index'] if market or route['target']['levelIndex'] is None else route['target']['levelIndex']
    price=num(route['estimatedPrice'] if market else route['target']['price'])
    minimum=(num(source.get('cell_min_net_usdt') if source.get('cell_min_net_usdt') is not None else symbol['min_net_profit_usdt'])*quantity/num(source['quantity'])) if not market else Decimal(0)
    proof=dict(proof,inventoryCapacity=capacity,routePhase='PLANNED',successorId=identity,successorLink=link,successorQuantity=str(quantity))
    if planned_fee is not None:proof['plannedFeeEvidence']=planned_fee  # verified Bybit Demo only
    with worker.database.connect() as c:
        if row.get('order_id'):
            changed=c.execute("UPDATE grid_orders SET status='POST_ONLY_REPLACED',executed_quantity=%s WHERE id=%s AND status='CANCELLED' AND manual_cancelled RETURNING id",
                              (num(proof['executedQuantity']),row['order_id'])).fetchone()
            if not changed:raise ValueError('The original cell has already been processed; re-transfer is prohibited.')
        else:
            # Retain the filled part's allocation without duplicating the native
            # pair SELL identity already recorded in the pair journal.
            c.execute("""INSERT INTO grid_orders(id,run_id,symbol,cycle_number,level_index,order_link_id,
                role,side,order_type,price,quantity,status,reduce_only,post_only,paired_order_id,source_fill_quantity,
                cell_min_net_usdt,executed_quantity,manual_cancelled)
                VALUES(%s,%s,%s,%s,%s,%s,'CELL_SELL','Sell','Limit',%s,%s,'POST_ONLY_REPLACED',true,true,%s,%s,%s,%s,true)""",
                (uuid4(),row['run_id'],row['symbol'],row['cycle_number'],source['level_index'],'chrt'+identity.replace('-','')[:27],
                 row['price'],row['quantity'],source.get('paired_order_id'),source.get('source_fill_quantity'),num(source.get('cell_min_net_usdt') or 0),num(proof['executedQuantity'])))
        c.execute("""INSERT INTO grid_orders(id,run_id,symbol,cycle_number,level_index,order_link_id,
            role,side,order_type,price,quantity,status,reduce_only,post_only,paired_order_id,source_fill_quantity,
            cell_min_net_usdt,manual_cancelled,manual_price,buy_reentry_quote)
            VALUES(%s,%s,%s,%s,%s,%s,'CELL_SELL','Sell',%s,%s,%s,'MANUAL_ROUTE_PLANNED',true,%s,%s,%s,%s,%s,true,%s)""",
            (identity,row['run_id'],row['symbol'],row['cycle_number'],level,link,'Market' if market else 'Limit',price,quantity,
             not market,source.get('paired_order_id'),source.get('source_fill_quantity'),minimum,market,
             Jsonb(dict(kind=MARKER,cancelId=str(row['id']),destination=route['kind'],noReentry=bool(market or source.get('pairSource') or symbol['status']=='POSITION_ONLY'),targetNativeId=route.get('target',{}).get('nativeOrderId')))))
        c.execute("UPDATE grid_order_cancellations SET status='ACCEPTED',proof=%s,message=%s,updated_at=now() WHERE id=%s",
                  (Jsonb(proof),'Cancellation confirmed; preparing the selected use of the quantity.',row['id']))
    return advance(worker,client,symbol,dict(row,proof=proof))


def _native_decimal(value):
    """Strict Native number: str/int/Decimal, finite. None, bool, '', NaN, Infinity are refused."""
    if isinstance(value,bool) or not isinstance(value,(str,int,Decimal)):
        raise ValueError('Invalid data for the open transfer order.')
    try:result=Decimal(str(value).strip())
    except (InvalidOperation,ValueError):raise ValueError('Invalid data for the open transfer order.') from None
    if not result.is_finite():raise ValueError('Invalid data for the open transfer order.')
    return result


def _confirm_open_demo(db,client,symbol,row,proof,child):
    """confirm a SENT Limit successor from ONE fresh current-open Native read.

    Caller guarantees: verified Bybit Demo (database identity, no fee read), SELL route, Limit child,
    and an order history with no record of the child link. Every check below is an exact match
    against the journaled child; anything malformed, duplicated, contradictory, terminal or absent
    raises (-> UNCERTAIN). Nothing is ever sent, cancelled or re-sourced here; quantities, fills,
    fees, TP/SL and inventory are only read, never derived.
    """
    if (str(child['run_id'])!=str(symbol['run_id']) or child['symbol']!=symbol['symbol']
            or str(row['run_id'])!=str(symbol['run_id']) or row['symbol']!=symbol['symbol']
            or child['cycle_number']!=row['cycle_number'] or child['side']!='Sell'
            or child['order_type']!='Limit' or child['reduce_only'] is not True or child['post_only'] is not True):
        raise ValueError('The transfer journal does not match the source cycle.')
    link=child['order_link_id'];saved=str(child['exchange_order_id']) if child.get('exchange_order_id') else None
    if not link:raise ValueError('The transfer journal does not contain the order ID.')
    facts=client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(facts,list) or any(not isinstance(f,dict) for f in facts):
        raise ValueError('No complete list of open orders is available to reconcile the transfer.')
    related=[f for f in facts if f.get('orderLinkId')==link or (saved is not None and str(f.get('orderId'))==saved)]
    if not related:raise ValueError('The exchange has not yet confirmed the only transfer order.')
    if len(related)!=1:raise ValueError('Multiple open orders match the transfer; waiting for reconciliation.')
    f=related[0];native_id=f.get('orderId')
    if f.get('orderLinkId')!=link or native_id in (None,'') or (saved is not None and str(native_id)!=saved):
        raise ValueError('The exchange transfer ID does not match.')
    if (f.get('symbol')!=symbol['symbol'] or f.get('side')!='Sell' or f.get('orderType')!='Limit'
            or f.get('reduceOnly') is not True or f.get('timeInForce') not in {'GTX','PostOnly'}):
        raise ValueError('The exchange has not confirmed the transfer order\'s type, reduce-only or PostOnly.')
    quantity=Decimal(child['quantity']);qty=_native_decimal(f.get('qty'))
    if quantity<=0 or qty!=quantity:raise ValueError('The exchange has not confirmed the sell quantity or reduce-only setting.')
    if _native_decimal(f.get('price'))!=Decimal(child['price']):raise ValueError('Price or PostOnly transfer not confirmed.')
    filled=_native_decimal(f.get('cumExecQty'));status=f.get('orderStatus')
    if status not in OPEN_STATUSES:
        # Terminal or unknown: an open list never proves an outcome; history is required.
        raise ValueError('The transfer outcome requires confirmation from the exchange history.')
    if (status=='New' and filled!=0) or (status=='PartiallyFilled' and not 0<filled<quantity):
        raise ValueError('The executed sales volume has not been confirmed.')
    if 'leavesQty' in f:
        # Explicit Native remainder must agree exactly; absent key keeps the exact qty-cumExecQty proof.
        leaves=_native_decimal(f['leavesQty'])
        if leaves<0 or leaves!=quantity-filled:raise ValueError('The remaining sell quantity is not confirmed.')
    with db.connect() as c:c.execute('UPDATE grid_orders SET exchange_order_id=%s,status=%s,executed_quantity=%s,manual_cancelled=%s WHERE id=%s',
        (str(native_id),'PARTIALLY_FILLED' if filled else 'NEW',filled,False,child['id']))
    proof=dict(proof,routePhase='CONFIRMED',successorNativeId=str(native_id),destinationExecutedQuantity=str(filled),
               destinationRemainingQuantity=str(quantity-filled),successorConfirmation=OPEN_CONFIRMATION)
    return _save(db,row,proof,'DONE','Transfer confirmed: the remaining quantity is placed in a separate SELL at the selected cell price. Its original buy and fees are preserved.')


def advance(worker,client,symbol,row):
    """Read exact child identity after any send; never repeat an unknown send."""
    proof=dict(row['proof']);route=proof['destination'];db=worker.database
    with db.connect() as c:
        child=c.execute('SELECT * FROM grid_orders WHERE id=%s',(proof['successorId'],)).fetchone()
    if not child:raise ValueError('No activity log was found for the remaining quantity being reallocated.')
    if proof['routePhase']=='PLANNED':
        try:
            _same_cycle(row,symbol)
            send_fee=validate(worker,client,symbol,row,dict(cumExecQty=proof['executedQuantity']))
            if send_fee is not None:proof['sendFeeEvidence']=send_fee  # verified Bybit Demo only
            proof['inventoryCapacity']=_inventory(worker,client,symbol,num(child['quantity']),child['id'])
            if num(_positions(client,symbol)['size'])<num(child['quantity']):raise ValueError('The position size decreased before submission.')
        except Exception as exc:
            with db.connect() as c:c.execute("UPDATE grid_orders SET status='CANCELLED',manual_cancelled=true WHERE id=%s",(child['id'],))
            return _fallback(worker,row,proof,exc)
        proof['routePhase']='SENT'
        with db.connect() as c:
            claimed=c.execute("UPDATE grid_orders SET status='SUBMISSION_UNCERTAIN' WHERE id=%s AND status='MANUAL_ROUTE_PLANNED' RETURNING id",(child['id'],)).fetchone()
            if not claimed:raise ValueError('Sending has already started; repetition is prohibited.')
            c.execute("UPDATE grid_order_cancellations SET proof=%s,updated_at=now() WHERE id=%s",(Jsonb(proof),row['id']))
        try:
            result=client.place_order(symbol=symbol['symbol'],side='Sell',order_type=child['order_type'],
                quantity=format(num(child['quantity']).normalize(),'f'),price=None if child['order_type']=='Market' else format(num(child['price']).normalize(),'f'),
                order_link_id=child['order_link_id'],time_in_force='IOC' if child['order_type']=='Market' else 'PostOnly',reduce_only=True)
            if result.get('orderId'):
                with db.connect() as c:c.execute('UPDATE grid_orders SET exchange_order_id=%s WHERE id=%s',(str(result['orderId']),child['id']))
                child=dict(child,exchange_order_id=str(result['orderId']))
        except Exception as exc:
            if getattr(exc,'rejected',False):
                with db.connect() as c:c.execute("UPDATE grid_orders SET status='CANCELLED',manual_cancelled=true WHERE id=%s",(child['id'],))
                return _fallback(worker,row,proof,exc)
            return _save(db,row,proof,'UNCERTAIN','The sell request was submitted; the exact outcome is not yet confirmed. Do not resubmit.')
    try:
        facts=client.order_history(symbol['symbol'],order_link_id=child['order_link_id']).get('list',[])
        matches=[f for f in facts if f.get('orderLinkId')==child['order_link_id'] and f.get('symbol')==symbol['symbol'] and f.get('side')=='Sell']
        if not matches and route['kind']=='SELL' and child['order_type']=='Limit':
            # Bybit history can omit a still-resting Limit. Only a database-verified Bybit
            # Demo may prove it from current open facts; Live/Binance/unbound get None with no query
            # and no extra native call (exact legacy route). A contradicted binding raises -> UNCERTAIN.
            if _demo_fee_account(db,client,symbol) is not None:
                return _confirm_open_demo(db,client,symbol,row,proof,child)
        if len(matches)!=1:raise ValueError('The exchange has not yet confirmed the only transfer order.')
        f=matches[0]
        if child.get('exchange_order_id') and str(f.get('orderId'))!=str(child['exchange_order_id']):raise ValueError('The exchange transfer ID does not match.')
        if f.get('reduceOnly') is not True or num(f.get('qty'))!=num(child['quantity']) or f.get('orderType')!=child['order_type']:
            raise ValueError('The exchange has not confirmed the sell quantity or reduce-only setting.')
        filled=num(f.get('cumExecQty'))
        if not 0<=filled<=num(child['quantity']):raise ValueError('The executed sales volume has not been confirmed.')
        status=f.get('orderStatus');market=route['kind']=='MARKET'
        if status=='Filled' and filled!=num(child['quantity']):raise ValueError('The full execution status does not coincide with the volume; We are waiting for reconciliation.')
        if market and status not in FINAL:raise ValueError('The market sale is still in progress.')
        if not market and status not in {'New','PartiallyFilled',*FINAL}:raise ValueError('SELL has not yet been confirmed.')
        if not market and (num(f.get('price'))!=num(child['price']) or f.get('timeInForce') not in {'GTX','PostOnly'}):raise ValueError('Price or PostOnly transfer not confirmed.')
        terminal=status in FINAL
        local='FILLED_PNL_PENDING' if filled==num(child['quantity']) else 'CANCELLED' if terminal else 'PARTIALLY_FILLED' if filled else 'NEW'
        with db.connect() as c:c.execute('UPDATE grid_orders SET exchange_order_id=%s,status=%s,executed_quantity=%s,manual_cancelled=%s WHERE id=%s',
            (str(f['orderId']),local,filled,market or (terminal and filled<num(child['quantity'])),child['id']))
        proof.update(routePhase='CONFIRMED',successorNativeId=str(f['orderId']),destinationExecutedQuantity=str(filled),destinationRemainingQuantity=str(num(child['quantity'])-filled))
        message=('Market sale confirmed. Sold '+str(filled)+'. The unsold balance remains under the general TP/SL.' if market else
                 'Transfer confirmed: the remaining quantity is placed in a separate SELL at the selected cell price. Its original buy and fees are preserved.')
        if terminal and filled<num(child['quantity']) and not market:message='The exchange completed the rescheduled SELL. The unsold balance remains under the general TP/SL.'
        return _save(db,row,proof,'DONE',message)
    except Exception as exc:return _save(db,row,proof,'UNCERTAIN','Reconciling the selected sale\'s outcome; do not resubmit. '+str(exc))



def observe_retained(worker,client,symbol):
    """Retained exits get exact terminal facts without starting ordinary BUYs."""
    with worker.database.connect() as c:
        rows=c.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND buy_reentry_quote->>'kind'=%s AND exchange_order_id IS NOT NULL
            AND status IN ('NEW','SUBMITTED','PARTIALLY_FILLED','FILLED_PNL_PENDING')""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],MARKER)).fetchall()
    for o in rows:
        facts=client.order_history(symbol['symbol'],order_link_id=o['order_link_id']).get('list',[])
        exact=[f for f in facts if str(f.get('orderId'))==str(o['exchange_order_id']) and f.get('orderLinkId')==o['order_link_id']]
        if len(exact)!=1:continue
        f=exact[0]
        if f.get('symbol')!=symbol['symbol'] or f.get('side')!='Sell' or f.get('reduceOnly') is not True or num(f.get('qty'))!=num(o['quantity']):continue
        filled=num(f.get('cumExecQty'))
        if not 0<=filled<=num(o['quantity']):continue
        status='FILLED_PNL_PENDING' if filled==num(o['quantity']) else 'CANCELLED' if f['orderStatus'] in FINAL else 'PARTIALLY_FILLED' if filled else 'NEW'
        pnl=None
        if status=='FILLED_PNL_PENDING':
            facts=client.closed_pnl_for_symbol(symbol['symbol']).get('list',[])
            exact=[r for r in facts if str(r.get('orderId'))==str(o['exchange_order_id'])]
            if len(exact)==1 and exact[0].get('closedPnl') is not None:
                from .grid_worker import _close_fact_state
                status,pnl=_close_fact_state(exact[0])
        with worker.database.connect() as c:
            c.execute('UPDATE grid_orders SET status=%s,executed_quantity=%s,closed_pnl_usdt=COALESCE(%s,closed_pnl_usdt),manual_cancelled=%s WHERE id=%s',
                      (status,filled,pnl,status.startswith('FILLED') or status=='CANCELLED',o['id']))
