"""Opt-in per-cycle exit below the BUY grid at a strictly positive cycle NET.

The caller holds the run advisory lock. FOK limits bound exit prices; uncertain
submissions are reconciled by exact identity and never replayed.
"""
import time
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from psycopg.types.json import Jsonb
from .exchange.bybit import BybitError
from .grid_budget_margin import number, original_buy_intentions
from .grid_budget_rebalance import fingerprint, signed
from .grid_ledger import Scope
from .grid_working_economics import working_cycle_economics
from .multi_grid import estimate_grid_market_close
from .grid_fee_valuation import fee_valuation

ZERO = Decimal(0)
METHOD = 'GRID_DOWNSIDE_PROTECTION'


def trigger_price(symbol, levels):
    prices = [number(r['price']) for r in sorted(levels, key=lambda r: r['level_index'])]
    if len(prices) != int(symbol['grid_count']) + 1 or any(b <= a for a,b in zip(prices,prices[1:])):
        raise ValueError('Grid levels for protection have not been confirmed.')
    # Match the minimum adjacent rounded step used by the saved grid planner.
    step = min(b-a for a,b in zip(prices,prices[1:]))
    lower = number(symbol.get("buy_trailing_floor") or prices[0])
    threshold = lower - 2 * step
    if threshold <= ZERO:
        raise ValueError('The protection threshold is below the permissible price.')
    return threshold


def identity(p):
    return {**fingerprint(p), "updatedTime": str(p.get("updatedTime", ""))}


def position(client, name):
    rows = client.position(name).get('list')
    if not isinstance(rows,list):
        raise ValueError('The position to be protected is unconfirmed.')
    active = [p for p in rows if number(p.get('size',0)) > ZERO]
    if not active:
        return None
    if len(active)!=1 or active[0].get('symbol')!=name or active[0].get('side')!='Buy' or str(active[0].get('positionIdx'))!='0':
        raise ValueError('Protection requires one LONG position.')
    return active[0]


def binance_net_at_mark(client, symbol, orders, before, end):
    entries = [o for o in orders if o['role']=='ENTRY']
    if len(entries)!=1 or not entries[0].get('exchange_order_id'):
        raise ValueError('There is no exact starting entry for the cycle.')
    entry = entries[0]
    facts = client.order_history(symbol['symbol'],order_link_id=entry['order_link_id']).get('list') or []
    exact = [f for f in facts if str(f.get('orderId'))==str(entry['exchange_order_id'])
             and f.get('orderLinkId')==entry['order_link_id'] and f.get('symbol')==symbol['symbol']
             and f.get('side')=='Buy' and f.get('orderStatus')=='Filled'
             and number(f.get('cumExecQty'))==number(symbol['initial_market_quantity'])]
    if len(exact)!=1:
        raise ValueError('The exchange has not confirmed the entry of the current cycle.')
    start = int(exact[0]['createdTime'])
    history = client.execution_history_window(symbol['symbol'],start_ms=start,end_ms=end)
    margin = client.position_margin_history_window(symbol['symbol'],start_ms=start,end_ms=end)
    if history.get('historyComplete') is not True or margin.get('historyComplete') is not True:
        raise ValueError('The monetary history of the cycle is incomplete.')
    owned = {str(o['exchange_order_id']) for o in orders if o.get('exchange_order_id')}
    qty = gross = fees = entry_qty = ZERO
    seen = set()
    for f in history['list']:
        identity = str(f['id'])
        if identity in seen or f.get('symbol')!=symbol['symbol'] or str(f.get('orderId')) not in owned or f.get('positionSide')!='BOTH':
            raise ValueError('Extraneous or repeated execution in a cycle.')
        seen.add(identity)
        q = number(f['qty'])
        if q<=ZERO or f.get('side') not in {'BUY','SELL'}:
            raise ValueError('Invalid filled quantity.')
        qty += q if f['side']=='BUY' else -q
        if str(f['orderId'])==str(entry['exchange_order_id']):
            if f['side']!='BUY': raise ValueError('Wrong side of ENTRY.')
            entry_qty += q
        gross += signed(f['realizedPnl'])
    if entry_qty!=number(symbol['initial_market_quantity']) or qty!=number(before['size']):
        raise ValueError('The execution history does not match the position.')
    fees, _ = fee_valuation(history['list'], client)
    wallet = funding = ZERO
    for r in margin['list']:
        if r.get('symbol')!=symbol['symbol'] or r.get('asset')!='USDT' or r.get('positionSide')!='BOTH':
            raise ValueError('The margin history of this position has not been verified.')
        amount = signed(r['amount'])
        if r.get('type') not in {1,2} or (r['type']==1 and amount<0) or (r['type']==2 and amount>0):
            raise ValueError('Wrong direction of margin change.')
        if r.get('deltaType')=='FUNDING_FEE': funding += amount
        elif r.get('deltaType') not in {'TRADE','USER_ADJUST'}:
            raise ValueError('Unknown monetary event of the cycle.')
        wallet += amount
    if wallet!=number(before['isolatedWallet']):
        raise ValueError('The margin history has not yet agreed with the position wallet.')
    unrealized = qty*(number(before['markPrice'])-number(before['avgPrice']))
    return gross-fees+funding+unrealized


def exit_limit(net_at_mark, quantity, mark, fee, tick, minimum, *, direction=1):
    if quantity<=0 or mark<=0 or tick<=0 or not 0<=fee<1:
        raise ValueError('Invalid data for protective closing price.')
    if direction == -1:
        raw = (quantity*mark+net_at_mark-minimum)/(quantity*(1+fee))
        price = (raw/tick).to_integral_value(rounding=ROUND_FLOOR)*tick
        estimate = net_at_mark+quantity*(mark-price)-quantity*price*fee
        if estimate <= minimum:
            price -= tick
            estimate = net_at_mark+quantity*(mark-price)-quantity*price*fee
        if price <= 0:
            raise ValueError('No positive price yields a profitable SHORT close.')
        return price, estimate
    raw = (quantity*mark-net_at_mark+minimum)/(quantity*(1-fee))
    price = max(tick,(raw/tick).to_integral_value(rounding=ROUND_CEILING)*tick)
    estimate = net_at_mark+quantity*(price-mark)-quantity*price*fee
    if estimate<=minimum:
        price += tick
        estimate = net_at_mark+quantity*(price-mark)-quantity*price*fee
    return price,estimate


def sufficient_bids(book, quantity, floor):
    bids = book.get('b') or []
    remaining = quantity
    last = None
    for raw_price,raw_qty,*_ in bids:
        price,q = number(raw_price),number(raw_qty)
        if price<=0 or (last is not None and price>last):
            raise ValueError('Order of order book prices has not been confirmed.')
        last = price
        if price<floor: break
        remaining -= min(remaining,q)
        if remaining==0: return True
    return False


def grid_open_orders(client, symbol, orders, *, snapshot=None):
    """Keep proven full-position TP/SL live; unknown orders still block exit."""
    opens = client.open_orders_for_symbol(symbol['symbol']).get('list') if snapshot is None else snapshot
    if not isinstance(opens, list):
        raise ValueError('There is no complete list of open orders.')
    owned = {str(o['exchange_order_id']) for o in orders if o.get('exchange_order_id')}
    regular, protections, identities = [], set(), set()
    for row in opens:
        identity = str(row.get('orderId') or '')
        if not identity or identity in identities:
            raise ValueError('The uniqueness of the open order list has not been confirmed.')
        identities.add(identity)
        if identity in owned:
            regular.append(row)
            continue
        kind = row.get('stopOrderType')
        expected = symbol.get('take_profit_price' if kind == 'TakeProfit' else 'stop_loss_price')
        native = getattr(client, 'is_full_position_protection', lambda _: False)
        try:
            valid = (kind in {'TakeProfit', 'StopLoss'} and kind not in protections
                     and row.get('symbol') == symbol['symbol'] and row.get('side') == 'Sell'
                     and row.get('reduceOnly') is True
                     and row.get('orderStatus') in {'New', 'Untriggered'}
                     and number(expected or 0) > 0 and number(row.get('triggerPrice')) == number(expected)
                     and int(row.get('createdTime') or 0) >= int(symbol['started_at'].timestamp()*1000)
                     and native(row))
        except (ValueError, TypeError, KeyError, ArithmeticError):
            valid = False
        if not valid:
            raise ValueError('There are orders outside the current cycle; automatic closing is blocked.')
        protections.add(kind)
    return regular


def quote(client, run, symbol, orders, levels, *, closing=False):
    before = position(client,symbol['symbol'])
    if before is None: return {'status':'FLAT'}
    trigger = trigger_price(symbol,levels)
    result = {'status':'WAITING_PRICE','triggerPrice':str(trigger),'asOfMs':int(time.time()*1000)}
    if not closing and number(before['markPrice'])>trigger: return result
    opens = grid_open_orders(client, symbol, orders)
    if any(o.get('side')=='Buy' for o in opens):
        return {**result,'status':'WAITING_BUYS'}
    if not closing and original_buy_intentions(symbol,levels,orders)[1]!=0:
        return {**result,'status':'WAITING_BUYS'}
    end = client._clock_ms() if hasattr(client,'_clock_ms') else int(time.time()*1000)
    basis_mark = number(before['markPrice'])
    if getattr(client,'exchange','BYBIT')=='BINANCE':
        net = binance_net_at_mark(client,symbol,orders,before,end)
    else:
        accounting = working_cycle_economics(Scope('BYBIT',str(run['exchange_connection_id']),str(run['id']),symbol['symbol'],int(symbol['cycle_number'])),
                                             {**symbol,'orders':orders},client,end_ms=end)
        if accounting.get('totalStatus')!='READY': raise ValueError('NET or funding cycle is not confirmed.')
        net = signed(accounting['totalCycleNetUsdt'])
        basis_mark = number(accounting['markPrice'])
    after = position(client,symbol['symbol'])
    if not after or identity(before)!=identity(after) or int(after.get('updateTime') or after.get('updatedTime') or 0)>end:
        raise ValueError('The position changed during the defense calculation.')
    # Use the current mark from the accounting snapshot for this calculation;
    # orderbook depth, not Mark, proves a sellable strictly profitable exit.
    fee_rows = client.fee_rate(symbol['symbol']).get('list') or []
    if len(fee_rows)!=1: raise ValueError('Exit fee not confirmed.')
    fee = max(number(fee_rows[0]['takerFeeRate']),number(symbol['taker_fee_rate']))
    minimum = number(symbol['investment_usdt'])*number(symbol.get('downside_profit_buffer_pct',0))/100
    limit,estimate = exit_limit(net,number(before['size']),basis_mark,fee,number(symbol['tick_size']),minimum)
    result.update(status='WAITING_NET',limitPrice=str(limit),minimumNetUsdt=str(minimum),minimumExitNetUsdt=str(estimate),quantity=str(before['size']))
    book = client.orderbook(symbol['symbol'],limit=50)
    # Reuse the popup's full-volume orderbook calculation. Its estimated entry
    # fee is not charged again: net already includes every actual cycle fee.
    preview = estimate_grid_market_close(quantity=number(before['size']),
        average_price=number(before['avgPrice']), grid_profit=ZERO,
        taker_fee_rate=fee, bids=list(book.get('b') or []))
    full_net = net + preview['positionGrossUsdt'] - number(before['size'])*(basis_mark-number(before['avgPrice'])) - preview['estimatedExitFeeUsdt']
    result.update(estimatedFullCloseNetUsdt=str(full_net),exitVwap=str(preview['exitVwap']),timeInForce='FOK')
    if full_net <= minimum or not sufficient_bids(book,number(before['size']),limit): return result
    final = position(client,symbol['symbol'])
    if not final or identity(before)!=identity(final): raise ValueError('The position changes before the protective close.')
    return {**result,'status':'READY'}


def state(worker,symbol,data):
    with worker.database.connect() as db:
        db.execute('UPDATE grid_run_symbols SET downside_protection_state=%s,error_text=CASE WHEN %s THEN NULL ELSE error_text END,updated_at=now() WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                   (Jsonb(data),data.get('status') != 'UNCONFIRMED',symbol['run_id'],symbol['symbol'],symbol['cycle_number']))


def load(worker,symbol):
    with worker.database.connect() as db:
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s ORDER BY created_at',
                            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
        levels = db.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY level_index',
                            (symbol['run_id'],symbol['symbol'])).fetchall()
    return orders,levels


def supervise(worker,client,run,symbol,current):
    orders,levels = load(worker,symbol)
    try:
        result = quote(client,run,symbol,orders,levels)
    except (ValueError,KeyError,TypeError,ArithmeticError,BybitError) as exc:
        state(worker,symbol,{'status':'UNCONFIRMED','message':str(exc)})
        return False
    state(worker,symbol,result)
    if result['status']!='READY': return False
    # Durable lifecycle transition before cancellation or any close submission.
    with worker.database.connect() as db:
        begun = db.execute("""UPDATE grid_run_symbols SET status='RESTARTING',close_method=%s
            WHERE run_id=%s AND symbol=%s AND status='RUNNING' AND downside_protection_enabled=true
              AND cycle_generation=%s AND downside_protection_revision=%s RETURNING symbol""",
            (METHOD,symbol['run_id'],symbol['symbol'],symbol['cycle_generation'],symbol['downside_protection_revision'])).fetchone()
        if not begun:
            return False  # A user disabled/changed this policy while economics were read.
    continue_close(worker,client,run,{**symbol,'status':'RESTARTING','close_method':METHOD})
    return True


def reconcile_attempt(worker, client, symbol, orders):
    attempts = [o for o in orders if o['role']=='FINAL_CLOSE' and o.get('post_only') is False and o.get('order_type')=='Limit']
    if attempts and not (attempts[-1]['status']=='REJECTED' and not attempts[-1].get('exchange_order_id')):
        last = attempts[-1]
        # FOK (or pre-upgrade IOC) ambiguity is resolved by its exact immutable identity, never replayed.
        facts = client.order_history(symbol['symbol'],order_link_id=last['order_link_id']).get('list') or []
        exact = [f for f in facts if f.get('orderLinkId')==last['order_link_id'] and f.get('symbol')==symbol['symbol']]
        if len(exact)!=1:
            state(worker,symbol,{'status':'UNCONFIRMED','message':'We are waiting for confirmation of the previous protective order.'})
            return False
        f = exact[0]
        if (f.get('side')!='Sell' or f.get('reduceOnly') is not True or f.get('orderType')!='Limit'
                or number(f.get('qty'))!=number(last['quantity']) or number(f.get('price'))!=number(last['price'])
                or f.get('timeInForce')!=(last.get('time_in_force') or 'IOC') or (last.get('exchange_order_id') and str(f.get('orderId'))!=str(last['exchange_order_id']))):
            raise BybitError('The protective order does not comply with the retained intent.')
        status = f.get('orderStatus')
        with worker.database.connect() as db:
            db.execute('UPDATE grid_orders SET exchange_order_id=%s,executed_quantity=%s,status=%s,updated_at=now() WHERE id=%s',
                       (f['orderId'],f['cumExecQty'],{'Filled':'FILLED','Cancelled':'CANCELLED','PartiallyFilledCanceled':'CANCELLED','Rejected':'REJECTED','Deactivated':'DEACTIVATED'}.get(status,'SUBMISSION_UNCERTAIN'),last['id']))
        if status not in {'Filled','Cancelled','PartiallyFilledCanceled','Rejected','Deactivated'}: return False
        last['exchange_order_id']=f['orderId']
    return True


def continue_close(worker,client,run,symbol):
    orders,levels = load(worker,symbol)
    # A missing close reply must not starve enabled liquidation protection.
    # Native flatness suppresses margin; close identity still gates every retry.
    current = position(client,symbol['symbol'])
    if current is None: return
    from .grid_auto_margin import supervise_auto_margin
    supervise_auto_margin(worker.database, client, symbol, current)
    if (symbol.get('auto_margin_state') or {}).get('status') in {'UNCERTAIN', 'VERIFYING'}:
        return  # Reconcile collateral before valuing or submitting a close.
    if not reconcile_attempt(worker, client, symbol, orders): return
    try:
        opens = grid_open_orders(client, symbol, orders)
    except ValueError as exc:
        state(worker, symbol, {'status':'UNCONFIRMED', 'message':str(exc)})
        return
    # Preserve native TP/SL through cancellation and subsequent NET waiting.
    for o in opens: client.cancel_order(symbol['symbol'],order_id=str(o['orderId']))
    if grid_open_orders(client, symbol, orders):
        raise BybitError('We are waiting for confirmation of cancellation of Grid orders before closing.')
    current = position(client,symbol['symbol'])
    if current is None: return
    worker._ensure_position_protection(client,symbol,current)
    try:
        result = quote(client,run,symbol,orders,levels,closing=True)
    except (ValueError,KeyError,TypeError,ArithmeticError,BybitError) as exc:
        state(worker,symbol,{'status':'UNCONFIRMED','message':str(exc)})
        return
    state(worker,symbol,result)
    if result['status']!='READY': return
    link = worker._link(symbol['run_id'],symbol['symbol'],symbol['cycle_number'],'G',None)
    identity = worker._record_order(symbol,role='FINAL_CLOSE',side='Sell',order_type='Limit',quantity=result['quantity'],price=result['limitPrice'],level_index=None,link_id=link,exchange_order_id=None,reduce_only=True,post_only=False,status='SUBMISSION_UNCERTAIN',time_in_force='FOK')
    state(worker,symbol,{**result,'status':'CLOSING','orderId':identity,'timeInForce':'FOK'})
    try:
        answer = client.place_order(symbol=symbol['symbol'],side='Sell',order_type='Limit',quantity=result['quantity'],price=result['limitPrice'],time_in_force='FOK',order_link_id=link,reduce_only=True)
    except BybitError as exc:
        if getattr(exc,'rejected',False):
            worker._mark_order(identity,'REJECTED')
        raise
    with worker.database.connect() as db:
        db.execute('UPDATE grid_orders SET exchange_order_id=%s,status=%s,updated_at=now() WHERE id=%s',(answer.get('orderId'),'SUBMITTED' if answer.get('orderId') else 'SUBMISSION_UNCERTAIN',identity))


def confirm_flat(worker, client, symbol):
    """Prove flat inventory, including a fallback TP/SL racing the IOC.

    A cancelled TP with zero execution must not strand a cycle whose owned
    cell SELLs finished during cancellation. Foreign/manual closes fail closed.
    """
    if position(client, symbol['symbol']) is not None:
        return False, True
    orders, _ = load(worker, symbol)
    if not reconcile_attempt(worker, client, symbol, orders):
        return False, True
    entries = [o for o in orders if o['role'] == 'ENTRY' and o.get('exchange_order_id')]
    if len(entries) != 1:
        raise ValueError('The initial entry of the completed cycle is not confirmed.')
    entry = entries[0]
    facts = client.order_history(symbol['symbol'], order_link_id=entry['order_link_id']).get('list') or []
    exact = [f for f in facts if str(f.get('orderId')) == str(entry['exchange_order_id'])
             and f.get('orderLinkId') == entry['order_link_id'] and f.get('symbol') == symbol['symbol']]
    if len(exact) != 1:
        raise ValueError('The entry time of the completed cycle is not confirmed.')
    start = int(exact[0]['createdTime'])
    end = client._clock_ms() if hasattr(client, '_clock_ms') else int(time.time()*1000)
    history = client.execution_history_window(symbol['symbol'], start_ms=start, end_ms=end)
    if history.get('historyComplete') is not True:
        raise ValueError('Closed cycle executions have not yet been confirmed.')
    owned = {str(o['exchange_order_id']) for o in orders if o.get('exchange_order_id')}
    fallback = worker._filled_protection(client, symbol, not_before_ms=start)
    stop = bool((symbol.get('downside_protection_state') or {}).get('stopLoss')) or bool(fallback and 'StopLoss' in str(fallback.get('stopOrderType')))
    if fallback and str(fallback.get('orderId')) not in owned:
        stop = 'StopLoss' in str(fallback.get('stopOrderType'))
        expected = number(symbol.get('stop_loss_price' if stop else 'take_profit_price') or 0)
        if (fallback.get('symbol') != symbol['symbol'] or fallback.get('side') != 'Sell'
                or fallback.get('reduceOnly') is not True or expected <= 0
                or number(fallback.get('triggerPrice')) != expected):
            raise ValueError('Closed cycle protective TP/SL not confirmed.')
        link = str(fallback.get('protectionOrderLinkId') or fallback.get('orderLinkId') or '')
        if getattr(client, 'exchange', 'BYBIT') == 'BINANCE':
            if not link.startswith('chsl' if stop else 'chtp'):
                raise ValueError('TP/SL is not owned by CoinHelm.')
        elif fallback.get('tpslMode') != 'Full' or fallback.get('closeOnTrigger') is not True:
            raise ValueError('Full TP/SL of the current cycle is not confirmed.')
        order_id = str(fallback.get('orderId') or '')
        if not order_id or order_id.startswith('algo:'):
            raise ValueError('The TP/SL execution has not yet been published.')
        worker._record_order(symbol, role='FINAL_CLOSE', side='Sell', order_type='Market',
                             quantity=fallback['cumExecQty'], price=fallback['avgPrice'], level_index=None,
                             link_id=fallback.get('orderLinkId') or f'chguard-{order_id}',
                             exchange_order_id=order_id, reduce_only=True, post_only=False,
                             status='FILLED_PNL_PENDING')
        owned.add(order_id)
    inventory = entry_qty = ZERO
    seen = set()
    for f in history['list']:
        binance = getattr(client, 'exchange', 'BYBIT') == 'BINANCE'
        execution_id = str(f['id' if binance else 'execId'])
        side = str(f.get('side')).upper()
        if (execution_id in seen or str(f.get('orderId')) not in owned
                or f.get('symbol') != symbol['symbol'] or side not in {'BUY', 'SELL'}):
            raise ValueError('The ownership of the closed cycle executions has not been confirmed.')
        if binance and f.get('positionSide') != 'BOTH':
            raise ValueError('One-way closed cycle is not confirmed.')
        q = number(f['qty' if binance else 'execQty'])
        if q <= 0:
            raise ValueError('The closing volume has not been confirmed.')
        seen.add(execution_id)
        inventory += q if side == 'BUY' else -q
        if str(f.get('orderId')) == str(entry['exchange_order_id']):
            if side != 'BUY': raise ValueError('Wrong side of ENTRY.')
            entry_qty += q
    if inventory != 0 or entry_qty != number(symbol['initial_market_quantity']):
        raise ValueError('We are waiting for the full history of position closure.')
    if position(client, symbol['symbol']) is not None:
        raise ValueError('The position changed during the closing reconciliation.')
    state(worker, symbol, {'status': 'FLAT_CONFIRMED', 'stopLoss': stop})
    return True, not stop
