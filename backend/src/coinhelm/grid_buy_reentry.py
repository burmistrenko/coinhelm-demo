"""A sold cell's replacement BUY joins an actual pullback, once per intention.

Caller owns the run lock. Never amends accepted BUYs or retries uncertain sends.
Exact sold quantity, full cycle cash proof and original inventory cap are required.
"""
from decimal import Decimal, ROUND_DOWN
from psycopg.types.json import Jsonb
from .exchange.bybit import BybitError
from .grid_ledger import number
from .grid_geometry import buy_count, inventory_cap
from .grid_budget_margin import original_buy_intentions, remaining_intent
from .grid_budget_rebalance import PENDING_BUYS, rebalance_budget_margin, fingerprint
from .multi_grid import _close_floor, _snap_up

from .grid_flexible_cash import available_usdt, budget_position

ZERO = Decimal('0')


def quote(symbol, position, levels, book, tick, quantity, *, frozen=None, highest_pending=None, occupied=()):
    """One saved absolute step below min(Mark,bid); no invented percentage."""
    if (symbol.get('status') != 'RUNNING' or symbol.get('buy_paused')
            or position.get('side') != 'Buy' or str(position.get('positionIdx')) != '0'):
        raise ValueError('Repeated BUY requires a working Grid and one-way LONG.')
    prices = sorted(number(v['price'], 'saved level') for v in levels)
    if len(prices) != int(symbol['grid_count']) + 1:
        raise ValueError('Incomplete geometry of repeated BUY.')
    step = min(b-a for a,b in zip(prices,prices[1:]))
    tick = number(tick,'tick');qty=number(quantity,'quantity')
    mark=number(position['markPrice'],'Mark');avg=number(position['avgPrice'],'average')
    bid=number(book['b'][0][0],'bid');ask=number(book['a'][0][0],'ask')
    if not ZERO < bid < ask or min(step,tick,qty,mark,avg)<=ZERO:
        raise ValueError('There are no confirmed prices for re-BUY.')
    target = (number(frozen['price'],'frozen BUY') if frozen else
              ((min(mark,bid)-step)/tick).to_integral_value(rounding=ROUND_DOWN)*tick)
    if not ZERO < target < min(mark,bid):
        raise ValueError('A repeated BUY waits for a pullback without crossing the market.')
    if symbol.get('adaptive_ladder_enabled'):
        from .grid_adaptive_ladder import free_buy_price
        if frozen:
            if any(abs(target-number(v,'occupied BUY'))<step for v in occupied):
                raise ValueError('A fixed BUY is waiting for a free step; We don\'t change the price.')
        else:
            target = free_buy_price(target,step,occupied,tick)
    elif highest_pending is not None and target < number(highest_pending,'highest pending BUY') + step:
        raise ValueError('There is no free grid step near the market above the highest BUY; BUY orders are not stacked at the same price.')
    minimum=number(symbol['min_net_profit_usdt'],'minimum NET')*qty/number(symbol['quantity_per_cell'],'cell')
    response=_snap_up(max(target+step,_close_floor(max(target,avg),qty,minimum,
        number(symbol['taker_fee_rate'],'taker'),number(symbol['maker_fee_rate'],'maker'))),tick)
    if response >= number(symbol['take_profit_price'],'TP'):
        raise ValueError('There is no room below the overall TP for a profitable SELL following the replacement BUY.')
    return dict(price=str(target),response=str(response),step=str(step),mark=str(mark),bid=str(bid),ask=str(ask))


def affordability(symbol, position, proof, order, proposed, available, pending_quantity):
    """Reserve every intention, not just the newly freed cell. Never shrink risk capital."""
    qty=number(order['quantity'],'quantity');old=number(order['price'],'old BUY')
    target=number(proposed['price'],'new BUY');leverage=number(symbol['leverage'],'leverage')
    cap=inventory_cap(symbol)
    if symbol.get('adaptive_ladder_enabled') and number(pending_quantity,'pending quantity') > number(symbol['quantity_per_cell'],'cell')*buy_count(symbol):
        raise ValueError('A repeated BUY would exceed the specified number of BUY cells.')
    if number(position['size'],'size')+number(pending_quantity,'pending quantity') > cap:
        raise ValueError('A repeat BUY would exceed the original volume limit.')
    if leverage<=ZERO:raise ValueError('Unconfirmed leverage.')
    delta=max(ZERO,qty*(target-old))
    reserve=number(proof['buy_reserve'],'BUY reserve')+delta/leverage
    fees=number(proof['fee_reserve'],'fee reserve')+delta*number(symbol['taker_fee_rate'],'taker')
    capital=number(proof['capital'],'capital')+max(ZERO,Decimal(str(proof['actual_net'])))
    if number(proof['wallet'],'wallet')+reserve+fees > capital:
        raise ValueError('The cycle budget does not cover repeated BUY from the market.')
    unreserved=max(ZERO,reserve-number(position['openOrderInitialMargin'],'native BUY margin'))
    if unreserved+fees > number(available,'available USDT'):
        raise ValueError('Free USDT does not cover repeated BUY and other intentions.')
    return dict(buyReserve=str(reserve),feeReserve=str(fees),capital=str(capital),unreserved=str(unreserved))


def state(database,symbol,status,message,**extra):
    with database.connect() as c:
        c.execute('UPDATE grid_run_symbols SET buy_reentry_state=%s WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                  (Jsonb(dict(status=status,message=message,**extra)),symbol['run_id'],symbol['symbol'],symbol['cycle_number']))


def prepare(worker,client,symbol,order):
    """Freeze a proven price before the normal submission-uncertain journal/send."""
    scope=(symbol['run_id'],symbol['symbol'],symbol['cycle_number'])
    try:
        if (getattr(client,'exchange','') not in {'BINANCE','BYBIT'} or not symbol.get('average_sell_basis_enabled')
                or symbol.get('sell_strategy')!='POSITION_AVERAGE'):
            raise ValueError('A replacement BUY near the market requires average-entry-price SELL pricing to be enabled.')
        with worker.database.connect() as c:
            policy=c.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',scope[:2]).fetchone()
            if (not policy or policy['cycle_number']!=symbol['cycle_number']
                    or str(policy['cycle_generation'])!=str(symbol.get('cycle_generation'))
                    or not policy.get('buy_reentry_enabled') or not policy.get('average_sell_basis_enabled')
                    or policy.get('sell_strategy')!='POSITION_AVERAGE' or policy['status']!='RUNNING'):
                raise ValueError('The cycle or authorization for the replacement BUY changed.')
            # _place_cell may receive a partial cell quantity. Admission and cap
            # always use the saved original cell size, never that reduced slice.
            symbol=policy
            run=c.execute('SELECT user_id,exchange_connection_id FROM grid_runs WHERE id=%s',(scope[0],)).fetchone()
            local=c.execute('SELECT * FROM grid_orders WHERE id=%s AND run_id=%s AND symbol=%s AND cycle_number=%s',
                            (order['id'],*scope)).fetchone()
            source=c.execute("SELECT * FROM grid_orders WHERE id=%s AND run_id=%s AND symbol=%s AND cycle_number=%s AND role='CELL_SELL'",
                             (order['paired_order_id'],*scope)).fetchone()
            levels=c.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s',scope[:2]).fetchall()
            orders=c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',scope).fetchall()
            initial=c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s',scope).fetchone()
        if not local or local['status']!='WAITING_POST_ONLY' or local.get('exchange_order_id'):
            return None
        from .grid_operations import grid_operations
        if not run or grid_operations(worker.database,run['user_id'],run['exchange_connection_id']):
            raise ValueError('The account is undergoing a margin top-up or protective closure.')
        if (not source or source['status'] not in {'FILLED','FILLED_PNL_PENDING','FILLED_NET_UNCONFIRMED'}
                or source['quantity']!=local['quantity'] or not source.get('exchange_order_id')):
            raise ValueError('The volume of released SELL has not been confirmed.')
        facts=client.order_history(symbol['symbol'],order_link_id=source['order_link_id']).get('list') or []
        exact=[v for v in facts if str(v.get('orderId'))==str(source['exchange_order_id'])
               and v.get('orderLinkId')==source['order_link_id'] and v.get('symbol')==symbol['symbol']
               and v.get('side')=='Sell' and v.get('orderStatus')=='Filled'
               and number(v.get('cumExecQty'),'sold quantity')==number(local['quantity'],'quantity')]
        if len(exact)!=1:raise ValueError('The SELL has not yet been confirmed to be fully executed by the exchange.')
        position=next((p for p in client.position(symbol['symbol']).get('list',[]) if number(p['size'],'size')>ZERO),None)
        if not position:raise ValueError('The position is closed; repeated BUY does not create a new entry.')
        position = budget_position(client, position)
        if symbol.get('adaptive_ladder_enabled'):
            # Retire only surplus UNSENT, unfrozen replacements. Exchange orders
            # and uncertain submissions remain owned/reserved and are never replayed.
            orders = limit_unsent_slots(worker.database,symbol,orders)
            local = next(o for o in orders if str(o['id'])==str(local['id']))
            if local['status']=='REENTRY_RETIRED':
                return None
        book=client.orderbook(symbol['symbol'],limit=1)
        instrument=next(v for v in client.instrument_info(symbol['symbol'])['list'] if v['symbol']==symbol['symbol'])
        replaced={str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
        priced_buys=[number(o['price'],'pending BUY price') for o in orders
            if o['role']=='CELL_BUY' and o['status'] in PENDING_BUYS
            and str(o['id'])!=str(local['id']) and str(o['id']) not in replaced
            and remaining_intent(symbol,o)>ZERO
            and not (o['status']=='WAITING_POST_ONLY' and o.get('paired_order_id')
                     and not o.get('exchange_order_id') and not o.get('buy_reentry_quote'))]
        proposed=quote(symbol,position,levels,book,instrument['priceFilter']['tickSize'],local['quantity'],
            frozen=local.get('buy_reentry_quote'),highest_pending=max(priced_buys) if priced_buys else None,occupied=priced_buys)
        if not initial or initial['status'] not in {'CONFIRMED','NOT_REQUIRED'}:
            raise ValueError('There is no confirmed allocation of the original budget.')
        proof=rebalance_budget_margin(worker.database,client,symbol,initial,position=position,dry_run=True)
        if not isinstance(proof,dict):raise ValueError('The cycle\'s cash reconciliation has not yet been completed.')
        _,original=original_buy_intentions(symbol,levels,orders)
        replaced={str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
        paired=sum((remaining_intent(symbol,o) for o in orders if o['role']=='CELL_BUY'
                    and o.get('paired_order_id') and o['status'] in PENDING_BUYS and str(o['id']) not in replaced),ZERO)
        wallet=client.wallet_balance()
        available=available_usdt(client, wallet)
        funding=affordability(symbol,position,proof,local,proposed,available,original+paired)
        native=client.open_orders_for_symbol(symbol['symbol']).get('list') or []
        owned={str(o['exchange_order_id']):o for o in orders if o.get('exchange_order_id')}
        for v in native:
            own=owned.get(str(v['orderId']))
            if not own or v.get('orderLinkId')!=own['order_link_id'] or v.get('side')!=own['side']:
                raise ValueError('There is an unconfirmed open order on the coin.')
        fresh=next((p for p in client.position(symbol['symbol']).get('list',[]) if number(p['size'],'size')>ZERO),None)
        if not fresh or fingerprint(fresh)!=fingerprint(position):
            raise ValueError('The position changed during the preparation of a repeat BUY.')
        if worker._buy_is_paused(symbol):return None
        # Only an unsent known intention may be priced. A committed uncertainty
        # or a native identity must never be turned into a new submission.
        frozen=local.get('buy_reentry_quote') or {**proposed,**funding,'sourceSellId':str(source['id'])}
        with worker.database.connect() as c:
            claimed=c.execute("""UPDATE grid_orders SET price=%s,response_price=%s,buy_reentry_quote=%s,updated_at=now()
                WHERE id=%s AND status='WAITING_POST_ONLY' AND exchange_order_id IS NULL RETURNING id""",
                (Decimal(proposed['price']),Decimal(proposed['response']),Jsonb(frozen),local['id'])).fetchone()
        if not claimed:return None
        state(worker.database,symbol,'READY','The freed BUY order is prepared near the current market.',price=proposed['price'],quantity=str(local['quantity']))
        return Decimal(proposed['price'])
    except (BybitError,ValueError,KeyError,TypeError,ArithmeticError,StopIteration,IndexError) as exc:
        state(worker.database,symbol,'WAITING','Repeated BUY awaits verification: '+str(exc))
        return None


def pending(database,symbol):
    if not symbol.get('buy_reentry_enabled'):return False
    with database.connect() as c:
        return bool(c.execute("""SELECT id FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND role='CELL_BUY' AND paired_order_id IS NOT NULL AND status=ANY(%s) LIMIT 1""",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],['WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','BUY_PAUSED'])).fetchone())


def limit_unsent_slots(database,symbol,orders):
    replaced={str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
    pending_orders=[o for o in orders if o['role']=='CELL_BUY' and o['status'] in PENDING_BUYS
                    and str(o['id']) not in replaced and remaining_intent(symbol,o)>ZERO]
    total=sum((remaining_intent(symbol,o) for o in pending_orders),ZERO)
    limit=number(symbol['quantity_per_cell'],'cell')*buy_count(symbol)
    surplus=[]
    for item in sorted(pending_orders,key=lambda v:(str(v['created_at']),str(v['id'])),reverse=True):
        if total<=limit:break
        if (item['status']=='WAITING_POST_ONLY' and item.get('paired_order_id')
                and not item.get('exchange_order_id') and not item.get('buy_reentry_quote')):
            surplus.append(item)
            total-=remaining_intent(symbol,item)
    if total>limit:
        raise ValueError('The BUY limit is occupied by accepted or unconfirmed orders; a new BUY is waiting.')
    with database.connect() as c:
        for item in surplus:
            result=c.execute("""UPDATE grid_orders SET status='REENTRY_RETIRED',updated_at=now()
                WHERE id=%s AND run_id=%s AND symbol=%s AND cycle_number=%s
                AND status='WAITING_POST_ONLY' AND exchange_order_id IS NULL
                AND buy_reentry_quote IS NULL RETURNING id""",
                (item['id'],symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone()
            if not result:raise ValueError('The BUY intent changed during the limit check.')
            item['status']='REENTRY_RETIRED'
    return orders
