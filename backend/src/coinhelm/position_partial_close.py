"""Shared manual position reduction. Durable intention precedes one native send.

Exchange facts are normalized by existing adapters. Owner journals retain every
execution; pending reductions reserve inventory from the owner's residual TP.
"""
from contextlib import contextmanager
from decimal import Decimal
from uuid import UUID, uuid4
import time

from psycopg.types.json import Jsonb
from .exchange.bybit import BybitError
from .position_reservations import ACTIVE, reservation

FINAL = {'Filled', 'Cancelled', 'Rejected', 'Deactivated', 'PartiallyFilledCanceled'}


def number(value):
    try:
        result = Decimal(str(value))
        if not result.is_finite():
            raise ValueError()
        return result
    except (ArithmeticError, ValueError, TypeError) as exc:
        raise ValueError('The exchange has not confirmed the final numerical value.') from exc


def public(row):
    return dict(id=str(row['id']), symbol=row['symbol'], side=row['side'],
                orderType=row['order_type'], quantity=str(row['quantity']),
                price=str(row['price']) if row['price'] is not None else None,
                status=row['status'], executedQuantity=str(row['executed_quantity']),
                remainingQuantity=str(row['quantity']-row['executed_quantity']),
                nativeOrderId=row.get('exchange_order_id'), message=row['message'],
                quote=row['proof'], createdAt=row['created_at'].isoformat())


def owner(database, user_id, account_id, symbol):
    with database.connect() as db:
        ordinary = db.execute("""SELECT s.*,r.user_id,r.exchange_connection_id FROM grid_run_symbols s
            JOIN grid_runs r ON r.id=s.run_id WHERE r.user_id=%s AND r.exchange_connection_id=%s
            AND s.symbol=%s AND s.status NOT IN ('STOPPED','STOPPED_BY_SL')""",
            (user_id, account_id, symbol)).fetchall()
        if any(row['status'] == 'ERROR' for row in ordinary):
            account = db.execute('SELECT trading_mode FROM exchange_connections WHERE id=%s AND user_id=%s',
                                 (account_id, user_id)).fetchone()
            if account and account['trading_mode'] == 'DEMO':
                # Demo only: drop ordinary ERROR claims proved never-entered by the
                # existing strict classifier, one claim at a time. Unproven claims keep blocking.
                from .grid_neutral import ordinary_failed_starts
                kept = []
                for row in ordinary:
                    if row['status'] == 'ERROR':
                        try:
                            proved = ordinary_failed_starts(db, account_id, symbol, run_ids=[row['run_id']])
                        except ValueError:
                            proved = []
                        if [str(run_id) for run_id in proved] == [str(row['run_id'])]:
                            continue
                    kept.append(row)
                ordinary = kept
        signed = db.execute("""SELECT * FROM neutral_grid_runs WHERE user_id=%s AND exchange_connection_id=%s
            AND symbol=%s AND status<>'STOPPED'""", (user_id, account_id, symbol)).fetchall()
        calculator = db.execute("""SELECT * FROM calculator_orders WHERE user_id=%s AND exchange_connection_id=%s
            AND symbol=%s AND status IN ('SUBMITTING','SUBMITTED','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')""",
            (user_id, account_id, symbol)).fetchall()
    if len(ordinary)+len(signed)+len(calculator)>1:
        raise ValueError('Ambiguous position owner. Partial closing blocked.')
    if ordinary:
        row = ordinary[0]
        if row['status'] not in {'RUNNING', 'POSITION_ONLY'}:
            raise ValueError('Wait for the current Grid operation to complete.')
        return 'GRID', str(row['run_id']), str(row['cycle_generation']), row
    if signed:
        row = signed[0]
        if row['status'] not in {'RUNNING', 'POSITION_ONLY'}:
            raise ValueError('Wait for the current Grid operation to complete.')
        return 'SIGNED', str(row['id']), str(row['short_cycle_number']), row
    if calculator:
        row = calculator[0]
        if row['status'] != 'ACTIVE':
            raise ValueError('The Calculator entry or close has not yet completed.')
        return 'CALCULATOR', str(row['id']), str(row['order_link_id']), row
    return 'EXTERNAL', None, None, {}


def position(client, symbol):
    rows = client.position(symbol).get('list')
    if not isinstance(rows, list):
        raise ValueError('There is no confirmed exchange position.')
    rows = [p for p in rows if number(p.get('size', 0))>0]
    if (len(rows)!=1 or rows[0].get('symbol')!=symbol
            or rows[0].get('side') not in {'Buy','Sell'} or str(rows[0].get('positionIdx'))!='0'):
        raise ValueError('One confirmed position is required in one-way mode.')
    return rows[0]


def pending_owner(database, kind, identity, symbol):
    with database.connect() as db:
        if kind == 'GRID':
            rows = db.execute("SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND role IN ('CELL_SELL','FINAL_CLOSE') AND status IN ('WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED','MANUAL_ROUTE_PLANNED')",
                              (identity,symbol)).fetchall()
            if rows:raise ValueError('First, wait for pending SELL/TP and Grid cancellations to reconcile.')
        if kind == 'SIGNED':
            row = db.execute("SELECT 1 FROM neutral_grid_orders WHERE run_id=%s AND (status IN ('SENT','UNCERTAIN') OR pending_price IS NOT NULL OR (cancel_sent AND status='OPEN')) LIMIT 1",(identity,)).fetchone()
            if row:raise ValueError('First, wait for Grid submissions and cancellations to reconcile.')
        row = db.execute("""SELECT 1 FROM grid_commands WHERE status IN ('PENDING','PROCESSING')
            AND (run_id=%s::uuid OR calculator_order_id=%s::uuid) LIMIT 1""",(identity,identity)).fetchone() if identity else None
        if row:raise ValueError('Wait for the position owner\'s command to complete.')


TP_WAIT = ('WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED')


def tp_reconciliation_wait(database, row, kind, identity, owned):
    """Demo only: True only when every pending_owner blocker is the current ordinary
    LONG Grid's own FINAL_CLOSE TP being cancelled/replaced to release this partial reservation.
    Read-only. Anything else returns False and the legacy pending_owner abort applies."""
    proof=row.get('proof') or {}
    if (kind!='GRID' or row['owner_kind']!='GRID' or not identity or str(identity)!=str(row['owner_id'])
            or proof.get('adjustingTakeProfit') is not True or proof.get('positionSide')!='Buy' or row['side']!='Sell'
            or str(owned.get('run_id'))!=str(row['owner_id']) or owned.get('symbol')!=row['symbol']
            or str(owned.get('user_id'))!=str(row['user_id'])
            or str(owned.get('exchange_connection_id'))!=str(row['exchange_connection_id'])):
        return False
    with database.connect() as db:
        account=db.execute('SELECT trading_mode FROM exchange_connections WHERE id=%s AND user_id=%s',
                           (row['exchange_connection_id'],row['user_id'])).fetchone()
        if not account or account['trading_mode']!='DEMO':return False
        # Same scope and states as pending_owner, so no blocker can escape classification.
        rows=db.execute("SELECT role,status,cycle_number,order_type,post_only FROM grid_orders WHERE run_id=%s AND symbol=%s AND role IN ('CELL_SELL','FINAL_CLOSE') AND status IN ('WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED','MANUAL_ROUTE_PLANNED')",
                        (identity,row['symbol'])).fetchall()
        command=db.execute("""SELECT 1 FROM grid_commands WHERE status IN ('PENDING','PROCESSING')
            AND (run_id=%s::uuid OR calculator_order_id=%s::uuid) LIMIT 1""",(identity,identity)).fetchone()
    if command or not rows:return False
    return all(o['role']=='FINAL_CLOSE' and o['status'] in TP_WAIT and o['cycle_number']==owned['cycle_number']
               and o['order_type']=='Limit' and o['post_only'] is True for o in rows)


def tp_ids(database, kind, identity, row):
    """Only TP supervisors which implement pending partial reservations may shrink TP."""
    if kind == 'CALCULATOR':
        return {str(row['take_profit_exchange_order_id'])} if row.get('take_profit_exchange_order_id') else set()
    with database.connect() as db:
        if kind == 'GRID':
            rows = db.execute("SELECT exchange_order_id FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='FINAL_CLOSE' AND order_type='Limit' AND post_only",
                              (identity,row['symbol'],row['cycle_number'])).fetchall()
        elif kind == 'SIGNED' and row.get('cycle_native_tp_enabled') and row.get('retained_tp_mode','SOFTWARE')=='SOFTWARE':
            rows = db.execute("SELECT exchange_order_id FROM neutral_grid_orders WHERE run_id=%s AND kind='TP'",(identity,)).fetchall()
        else:rows=[]
    return {str(o['exchange_order_id']) for o in rows if o.get('exchange_order_id')}


def waiting_quantity(database,kind,identity,owned,side):
    with database.connect() as db:
        if kind=='SIGNED':
            rows=db.execute("SELECT quantity,executed_quantity FROM neutral_grid_orders WHERE run_id=%s AND kind='CELL' AND side=%s AND status='WAITING'",(identity,side)).fetchall()
        elif kind=='GRID':
            rows=db.execute("SELECT quantity,executed_quantity FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='CELL_SELL' AND status='WAITING_POST_ONLY'",(identity,owned['symbol'],owned['cycle_number'])).fetchall()
        else:rows=[]
    return sum((number(o['quantity'])-number(o['executed_quantity']) for o in rows),Decimal(0))


def capacity(client, symbol, position_row, *, adjustable=(), own_link=None):
    rows = client.open_orders_for_symbol(symbol).get('list')
    if not isinstance(rows,list):raise ValueError('There is no complete list of open orders.')
    closing = 'Sell' if position_row['side']=='Buy' else 'Buy'
    reserved = Decimal(0); seen=set()
    for row in rows:
        identity=str(row.get('orderId') or '')
        if not identity or identity in seen or row.get('symbol')!=symbol:
            raise ValueError('The uniqueness of the instrument\'s order list has not been confirmed.')
        seen.add(identity)
        if row.get('side')!=closing:continue
        if row.get('reduceOnly') is not True:
            raise ValueError('An extraneous order from the opposite side blocks the closure.')
        if own_link is not None and row.get('orderLinkId')==own_link:continue
        if getattr(client,'is_full_position_protection',lambda _:False)(row):
            continue  # Native full-position TP/SL follows the residual position.
        if row.get('orderType')!='Limit' or row.get('orderStatus') not in {'New','PartiallyFilled'}:
            raise ValueError('A conditional or unconfirmed closing order requires reconciliation.')
        quantity=number(row['qty']); filled=number(row['cumExecQty'])
        if not 0<=filled<=quantity:raise ValueError('Incorrect balance of the exchange order.')
        if identity not in adjustable:reserved+=quantity-filled
    return max(Decimal(0),number(position_row['size'])-reserved),reserved


def prepare(database, client, user_id, account_id, symbol, quantity, order_type, price=None):
    if client.exchange not in {'BINANCE','BYBIT'}:raise ValueError('The exchange is not supported.')
    quantity=number(quantity)
    if order_type not in {'Market','Limit'}:raise ValueError('Select Market or Limit.')
    kind,identity,revision,owned=owner(database,user_id,account_id,symbol)
    pending_owner(database,kind,identity,symbol)
    p=position(client,symbol);size=number(p['size']);average=number(p['avgPrice'])
    if average<=0:raise ValueError('The average price of the position has not been confirmed.')
    expected_side='Buy' if kind=='GRID' or (kind=='CALCULATOR' and owned['direction']=='LONG') else 'Sell' if kind=='CALCULATOR' else None
    if expected_side and p['side']!=expected_side:
        raise ValueError('The direction of the position does not coincide with its owner.')
    if kind=='SIGNED':
        with database.connect() as db:
            expected=db.execute("SELECT COALESCE(sum(executed_quantity * CASE WHEN side='Buy' THEN 1 ELSE -1 END),0) AS quantity FROM neutral_grid_orders WHERE run_id=%s",(identity,)).fetchone()['quantity']
        if number(expected)!=size*(1 if p['side']=='Buy' else -1):
            raise ValueError('The Grid activity log does not yet reconcile with the position. Wait for fill reconciliation.')
    if not 0<quantity<size:raise ValueError('Quantity must be greater than zero and less than the current position quantity. Use the normal close button to close the entire position.')
    instruments=client.instrument_info(symbol).get('list')
    exact=[i for i in instruments or [] if i.get('symbol')==symbol]
    if len(exact)!=1 or exact[0].get('settleCoin')!='USDT' or exact[0].get('status','Trading')!='Trading':raise ValueError('Linear USDT contract filters are not confirmed.')
    instrument=exact[0];lot=instrument['lotSizeFilter'];step=number(lot['qtyStep'])
    maximum=number(lot['maxMktOrderQty' if order_type=='Market' else 'maxOrderQty'])
    if step<=0 or quantity%step or not number(lot['minOrderQty'])<=quantity<=maximum:
        raise ValueError(f'The volume must comply with the {step} step and exchange restrictions.')
    book=client.orderbook(symbol,limit=50)
    if order_type=='Market':
        left=quantity;value=Decimal(0)
        for level in book.get('b' if p['side']=='Buy' else 'a',[]):
            px,depth=map(number,level[:2])
            if px<=0 or depth<0:raise ValueError('Incorrect market order book.')
            taken=min(left,depth);value+=taken*px;left-=taken
            if not left:break
        if left:raise ValueError('There is not enough confirmed order book depth for the selected volume.')
        estimate=value/quantity;limit=None
    else:
        limit=number(price);tick=number(instrument['priceFilter']['tickSize'])
        if tick<=0 or limit<=0 or limit%tick:raise ValueError('Specify a positive price taking into account the exchange step.')
        for key in ('minPrice','maxPrice'):
            bound=number(instrument['priceFilter'].get(key) or 0)
            if bound>0 and (limit<bound if key=='minPrice' else limit>bound):raise ValueError('The price exceeds the exchange limits.')
        estimate=limit
    if quantity*estimate<number(lot['minNotionalValue']):raise ValueError('The order notional is below the exchange minimum.')
    adjustable=tp_ids(database,kind,identity,owned)
    available,reserved=capacity(client,symbol,p,adjustable=adjustable)
    waiting=waiting_quantity(database,kind,identity,owned,'Sell' if p['side']=='Buy' else 'Buy')
    available=max(Decimal(0),available-waiting);reserved+=waiting
    if quantity>available:raise ValueError(f'Available {available}; {reserved} is occupied by other closing orders. First, release the required volume through order management.')
    if adjustable:
        remainder=available-quantity
        if remainder<=0 or remainder<number(lot['minOrderQty']) or remainder*estimate<number(lot['minNotionalValue']):
            raise ValueError('The balance under TP is less than the exchange minimum. Reduce the volume of partial closure.')
    try:rates=[r for r in client.fee_rate(symbol).get('list',[]) if r.get('symbol')==symbol]
    except BybitError:rates=[]
    fee_source='NATIVE'
    if len(rates)==1:rate=number(rates[0]['takerFeeRate'])
    else:
        with database.connect() as db:
            account=db.execute('SELECT trading_mode FROM exchange_connections WHERE id=%s AND user_id=%s',(account_id,user_id)).fetchone()
        saved=(owned.get('quote_payload') or {}).get('facts',{}).get('takerFeeRate') if kind=='CALCULATOR' else (owned.get('plan') or {}).get('takerFeeRate') if kind=='SIGNED' else owned.get('taker_fee_rate')
        if rates or not account or account['trading_mode']!='DEMO' or saved is None:
            raise ValueError('Exchange fees have not been confirmed.')
        rate=number(saved);fee_source='SAVED_DEMO_PLAN'
    if not 0<=rate<1:raise ValueError('Incorrect exchange fee.')
    gross=quantity*(estimate-average)*(1 if p['side']=='Buy' else -1)
    proof=dict(positionSide=p['side'],positionQuantity=str(size),averagePrice=str(average),
               availableQuantity=str(available),reservedQuantity=str(reserved),estimatedPrice=str(estimate),
               estimatedGrossUsdt=str(gross),exitFeeEstimateUsdt=str(quantity*estimate*rate),
               afterExitFeeEstimateUsdt=str(gross-quantity*estimate*rate),takerFeeRate=str(rate),
               feeSource=fee_source,
               observedAtMs=int(time.time()*1000),qtyStep=str(step),
               excludesEntryFeesAndFunding=True,adjustingTakeProfit=bool(adjustable))
    return dict(kind=kind,identity=identity,revision=revision,owned=owned,proof=proof,price=limit)


@contextmanager
def locked(database, account_id, identity):
    with database.connect() as guard:
        if identity:guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(identity,))
        guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('partial-close:'+str(account_id),))
        guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('extra-buy:'+str(account_id),))
        yield


def register(db,row,owned):
    if row['owner_kind']=='GRID':
        db.execute("""INSERT INTO grid_orders(id,run_id,symbol,cycle_number,order_link_id,role,side,order_type,
            price,quantity,status,reduce_only,post_only,manual_cancelled)
            VALUES(%s,%s,%s,%s,%s,'PARTIAL_CLOSE',%s,%s,%s,%s,'SUBMISSION_UNCERTAIN',true,false,true)""",
            (row['id'],row['owner_id'],row['symbol'],owned['cycle_number'],row['order_link_id'],row['side'],row['order_type'],row['price'],row['quantity']))
    elif row['owner_kind']=='SIGNED':
        db.execute("""INSERT INTO neutral_grid_orders(id,run_id,interval_index,leg,attempt,kind,side,price,
            quantity,order_link_id,status,time_in_force) VALUES(%s,%s,NULL,0,0,'PARTIAL_CLOSE',%s,%s,%s,%s,'SENT',%s)""",
            (row['id'],row['owner_id'],row['side'],row['price'],row['quantity'],row['order_link_id'],'GTC' if row['price'] else None))


def save(database,row,status,message,*,fact=None):
    filled=number(fact['cumExecQty']) if fact else row['executed_quantity']
    native_id=str(fact['orderId']) if fact else row.get('exchange_order_id')
    with database.connect() as db:
        result=db.execute("""UPDATE position_partial_closes SET status=%s,message=%s,executed_quantity=%s,
            exchange_order_id=%s,updated_at=now() WHERE id=%s RETURNING *""",
            (status,message,filled,native_id,row['id'])).fetchone()
        if row['owner_kind'] in {'GRID','SIGNED'}:
            table='grid_orders' if row['owner_kind']=='GRID' else 'neutral_grid_orders'
            native_status = 'FILLED' if status=='DONE' and filled==row['quantity'] else 'CANCELLED' if status in {'DONE','ABORTED'} else 'REJECTED' if status=='REJECTED' else 'SUBMISSION_UNCERTAIN' if table=='grid_orders' else 'UNCERTAIN'
            if fact and fact['orderStatus'] not in FINAL:native_status='NEW' if table=='grid_orders' else 'OPEN'
            db.execute(f'UPDATE {table} SET status=%s,executed_quantity=%s,exchange_order_id=%s,updated_at=now() WHERE id=%s',
                       (native_status,filled,native_id,row['id']))
            if table=='neutral_grid_orders' and fact:
                db.execute('UPDATE neutral_grid_orders SET avg_price=%s,proof=%s WHERE id=%s',
                           (number(fact.get('avgPrice') or 0),Jsonb(fact),row['id']))
    return result


WORKING = {'New','PartiallyFilled'}


def demo_bybit_working(database,client,row):
    """Bybit Demo only: Bybit Demo order history may omit a still-working
    original. Read-only fallback to the existing native open-order list; returns exactly one
    working row for the original link, or None (stay UNCERTAIN). Never proves fill/cancel."""
    if getattr(client,'exchange',None)!='BYBIT' or not row.get('exchange_connection_id') or not row.get('user_id'):
        return None
    with database.connect() as db:
        account=db.execute('SELECT exchange,trading_mode FROM exchange_connections WHERE id=%s AND user_id=%s',
                           (row['exchange_connection_id'],row['user_id'])).fetchone()
    if not account or account.get('exchange')!='BYBIT' or account.get('trading_mode')!='DEMO':return None
    response=client.open_orders_for_symbol(row['symbol'])
    rows=response.get('list') if isinstance(response,dict) else None
    if not isinstance(rows,list):raise ValueError('There is no complete list of open orders.')
    # Native list entries are objects; a malformed entry voids the uniqueness proof.
    if not all(isinstance(r,dict) for r in rows):raise ValueError('There is no complete list of open orders.')
    matches=[r for r in rows if r.get('orderLinkId')==row['order_link_id']]
    if not matches:return None
    if len(matches)!=1:raise ValueError('The exchange has not confirmed the exact side, price or volume of the closing.')
    f=matches[0];native_id=f.get('orderId')
    if (f.get('orderStatus') not in WORKING
            or not isinstance(native_id,str) or not native_id or any(c.isspace() for c in native_id)
            or any(f.get(key) is None for key in ('symbol','side','orderType','qty','cumExecQty'))
            or (row['price'] is not None and f.get('price') is None)):
        raise ValueError('The exchange has not yet confirmed the working or final status of the order.')
    # Native status consistency only (no new numeric rule): New is unfilled, PartiallyFilled is a proper partial.
    quantity=number(f['qty']);filled=number(f['cumExecQty'])
    if (quantity<=0 or (f['orderStatus']=='New' and filled!=0)
            or (f['orderStatus']=='PartiallyFilled' and not 0<filled<quantity)):
        raise ValueError('The exchange has not confirmed the exact side, price or volume of the closing.')
    return f


def reconcile(database,client,row):
    if row['status'] not in ACTIVE or row['status']=='PREPARING':return row
    rows=client.order_history(row['symbol'],order_link_id=row['order_link_id']).get('list')
    if not isinstance(rows,list):raise ValueError('No exact history is available for the submitted closing order.')
    matches=[r for r in rows if r.get('orderLinkId')==row['order_link_id']]
    if not matches:
        # History match, when present, stays authoritative; open-order fact only fills its absence.
        working=demo_bybit_working(database,client,row)
        if working is None:
            return save(database,row,'UNCERTAIN','The exchange has not yet confirmed the order. Re-submission is prohibited.')
        matches=[working]
    if len(matches)!=1:raise ValueError('Closing history is ambiguous.')
    f=matches[0];filled=number(f['cumExecQty'])
    if f.get('orderStatus') not in FINAL | {'New','PartiallyFilled'}:
        raise ValueError('The exchange has not yet confirmed the working or final status of the order.')
    if (f.get('symbol')!=row['symbol'] or f.get('side')!=row['side'] or f.get('reduceOnly') is not True
            or f.get('orderType')!=row['order_type'] or number(f['qty'])!=row['quantity']
            or (row.get('exchange_order_id') and str(f['orderId'])!=str(row['exchange_order_id']))
            or not row['executed_quantity']<=filled<=row['quantity']
            or (row['price'] is not None and (number(f['price'])!=row['price'] or f.get('timeInForce')!='GTC'))
            or (f['orderStatus']=='Filled' and filled!=row['quantity'])):
        raise ValueError('The exchange has not confirmed the exact side, price or volume of the closing.')
    terminal=f['orderStatus'] in FINAL
    status='DONE' if terminal else 'CANCELLING' if row.get('cancel_sent') else 'OPEN'
    return save(database,row,status,
                f"Filled {filled} of {row['quantity']}. "+('order completed.' if terminal else 'The remainder is awaiting execution.'),fact=f)


def advance(worker,client,row):
    db=worker.database
    if row['status']!='PREPARING':return reconcile(db,client,row)
    try:
        kind,identity,revision,owned=owner(db,str(row['user_id']),str(row['exchange_connection_id']),row['symbol'])
        if (kind,str(identity),revision)!=(row['owner_kind'],str(row['owner_id']),row['owner_revision']):
            raise ValueError('The owner or cycle of the position has changed.')
        p=position(client,row['symbol'])
        if p['side']!=row['proof']['positionSide'] or number(p['size'])!=number(row['proof']['positionQuantity']) or number(p['avgPrice'])!=number(row['proof']['averagePrice']):
            raise ValueError('The position changed before submission. Calculate again.')
        # Waiting TP cancellation/replacement is handled by its existing owner.
        available,_=capacity(client,row['symbol'],p)
        available-=waiting_quantity(db,kind,identity,owned,row['side'])
        if available<row['quantity']:
            return save(db,row,'PREPARING',f"The exchange confirms {max(Decimal(0),available)} available out of the selected {row['quantity']}. Awaiting confirmation that quantity is released and TP is adjusted. The sale has not been submitted.")
        if tp_reconciliation_wait(db,row,kind,identity,owned):
            return save(db,row,'PREPARING','Grid is still reconciling the cancellation and replacement of its TP for the reserved quantity. Waiting; the sale has not been submitted.')
        pending_owner(db,kind,identity,row['symbol'])
        prepare(db,client,str(row['user_id']),str(row['exchange_connection_id']),row['symbol'],row['quantity'],row['order_type'],row['price'])
    except ValueError as exc:return save(db,row,'ABORTED',str(exc)+' The sale has not been submitted.')
    with db.connect() as c:
        claimed=c.execute("UPDATE position_partial_closes SET status='SUBMITTING',message='The order is being submitted; do not resubmit.' WHERE id=%s AND status='PREPARING' RETURNING *",(row['id'],)).fetchone()
        if not claimed:return row
        register(c,claimed,owned)
    try:
        client.place_order(symbol=row['symbol'],side=row['side'],order_type=row['order_type'],
                           quantity=format(row['quantity'],'f'),price=format(row['price'],'f') if row['price'] is not None else None,
                           order_link_id=row['order_link_id'],time_in_force='GTC' if row['price'] is not None else None,reduce_only=True)
    except Exception as exc:
        return save(db,claimed,'REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN',
                    str(exc)+' Re-submission is prohibited.')
    return reconcile(db,client,claimed)


def monitor(worker):
    with worker.database.connect() as db:
        rows=db.execute('SELECT * FROM position_partial_closes WHERE status=ANY(%s) ORDER BY created_at',(list(ACTIVE),)).fetchall()
    for row in rows:
        try:
            with locked(worker.database,row['exchange_connection_id'],str(row['owner_id']) if row['owner_id'] else None):
                with worker._client(str(row['user_id']),connection_id=str(row['exchange_connection_id'])) as client:
                    with worker.database.connect() as db:
                        fresh=db.execute('SELECT * FROM position_partial_closes WHERE id=%s',(row['id'],)).fetchone()
                    advance(worker,client,fresh)
        except Exception as exc:
            # Preserve durable phase on read failure. In particular, no send replay.
            with worker.database.connect() as db:
                db.execute('UPDATE position_partial_closes SET message=%s,updated_at=now() WHERE id=%s',
                           ('We are waiting for reconciliation: '+str(exc),row['id']))
