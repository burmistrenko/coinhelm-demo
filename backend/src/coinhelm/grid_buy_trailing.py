"""Upward-only maker BUY amendments while only the TP reserve remains.

Run advisory lock is held by the caller. Every individual amend is journaled
before HTTP; an ambiguous response is resolved by exact ID and never replayed.
Original geometry and first entry/TP stay frozen. Moved BUYs own their SELL level.
"""
import uuid
import json
from decimal import Decimal, ROUND_DOWN
from psycopg.types.json import Jsonb
from .grid_ledger import number
from .grid_automation import allowed
from .grid_geometry import buy_count, inventory_cap
from .multi_grid import _close_floor, _snap_up
from .grid_buy_pause import exact_buy_fact
from .grid_budget_rebalance import fingerprint

from .grid_flexible_cash import available_usdt, budget_position

ZERO = Decimal('0')
PENDING = {'SUBMITTED','NEW','PARTIALLY_FILLED','WAITING_POST_ONLY','SUBMISSION_UNCERTAIN',
           'CANCEL_REQUESTED','BUY_PAUSED','PAUSE_CANCEL_REQUESTED','FILLED_PNL_PENDING'}


def buy_order_rows(client, symbol, link):
    rows = client.order_history(symbol, order_link_id=link).get('list') or []
    if not any(row.get('orderLinkId') == link for row in rows):
        # Bybit history may omit a resting New BUY. Identity, side, quantity
        # and execution checks remain in exact_buy_fact; absence proves nothing.
        rows = client.open_orders_for_symbol(symbol).get('list') or []
    return rows


def plan_ladder(symbol, position, orders, levels, book, tick, *, manual_reanchor=False, additional_only=False):
    """Pure preflight; no missing quantities, wider inventory or downward moves."""
    if (symbol.get('buy_paused') or symbol.get('status')!='RUNNING'
            or position.get('side')!='Buy' or str(position.get('positionIdx'))!='0'):
        return None
    reserve = number(symbol.get('initial_tp_reserve_quantity') or 0,'TP reserve')
    size = number(position['size'],'position size')
    if reserve<=0 or size<reserve or (not (manual_reanchor or additional_only) and size!=reserve):
        return None
    if not (manual_reanchor or additional_only) and any(o['role']=='CELL_SELL' and o['status'] in PENDING for o in orders):
        return None
    buys = [o for o in orders if o['role']=='CELL_BUY' and o['status'] in PENDING]
    # Full inventory remains reserved; only proven added BUYs get this exception.
    qty = sum((number(o['quantity'],'BUY quantity') for o in buys),ZERO)
    buys = [o for o in buys if not o.get('manual_price')]
    if additional_only:
        buys = [o for o in buys if o.get('additional_trailing_eligible')]
    if not buys or any(o['status'] not in {'NEW','SUBMITTED'} or not o.get('exchange_order_id')
                       or number(o.get('executed_quantity') or 0,'BUY fill')!=0 for o in buys):
        return None
    cap = inventory_cap(symbol)
    if qty+size>cap:
        raise ValueError('BUY exceed the saved Grid volume limit.')
    prices = sorted(number(v['price'],'level') for v in levels)
    step = min(b-a for a,b in zip(prices,prices[1:]))
    tick = number(tick,'tick');mark = number(position['markPrice'],'Mark')
    bid = number(book['b'][0][0],'bid');ask = number(book['a'][0][0],'ask')
    if not 0<bid<ask or step<=0 or tick<=0:
        raise ValueError('There is no confirmed step or order book.')
    # At least one whole saved step between moves; conservative downward tick rounding.
    nearest = ((min(mark,bid)-step)/tick).to_integral_value(rounding=ROUND_DOWN)*tick
    highest = max(number(o['price'],'BUY price') for o in buys)
    ordered = sorted(buys,key=lambda o:number(o['price'],'BUY price'),reverse=True)
    adaptive = symbol.get('adaptive_ladder_enabled')
    # A freed ladder may have holes even while its nearest BUY is already near
    # market. Compact those holes once, without buying or lowering any order.
    holes = adaptive and any(number(a['price'],'BUY price')-number(b['price'],'BUY price')>step+tick
                             for a,b in zip(ordered,ordered[1:]))
    if nearest<highest+step and not holes:
        return None
    ranks = {price: rank for rank,price in enumerate(sorted({number(o['price'],'BUY price') for o in ordered},reverse=True))}
    if adaptive:
        if sum((number(o['quantity'],'quantity') for o in buys),ZERO)>number(symbol['quantity_per_cell'],'cell')*buy_count(symbol):
            raise ValueError('The BUY number exceeds the adaptive grid limit.')
        nearest=max(nearest,max(number(o['price'],'BUY price')+ranks[number(o['price'],'BUY price')]*step for o in ordered))
    top_index = max(o['level_index'] for o in buys)
    result = []
    for rank,o in enumerate(ordered):
        target = nearest-(ranks[number(o['price'],'BUY price')] if adaptive else top_index-o['level_index'])*step
        target = (target/tick).to_integral_value(rounding=ROUND_DOWN)*tick
        before=number(o['price'],'BUY price')
        if target<before or (target==before and not adaptive) or target<=0 or target>=(min(mark,bid) if adaptive else ask):
            return None
        quantity = number(o['quantity'],'quantity')
        minimum = number(symbol['min_net_profit_usdt'],'NET')*quantity/number(symbol['quantity_per_cell'],'cell')
        average = max(target,number(position['avgPrice'],'average'))
        response = _snap_up(max(target+step,_close_floor(average,quantity,minimum,
            number(symbol['taker_fee_rate'],'taker'),number(symbol['maker_fee_rate'],'maker'))),tick)
        if response>=number(symbol['take_profit_price'],'TP'):
            return None
        result.append(dict(id=str(o['id']),exchange_id=str(o['exchange_order_id']),
            link=o['order_link_id'],quantity=str(quantity),before=str(o['price']),
            target=str(target),response=str(response),status='PLANNED'))
    if not any(Decimal(o['target'])>Decimal(o['before']) for o in result):return None
    if additional_only:
        result = [dict(item,recovery=True,additionalTrailing=True) for item in result]
    if manual_reanchor:
        result = [dict(item,recovery=True,manualReanchor=True) for item in result]
    return sorted(result,key=lambda o:Decimal(o['target']),reverse=True)


def recovery_plan(symbol, position, orders, interrupted, book, tick):
    """Finish saved targets only; never create cells or chase a new upper anchor."""
    if (symbol.get('buy_paused') or symbol.get('status')!='RUNNING'
            or position.get('side')!='Buy' or str(position.get('positionIdx'))!='0'
            or not any(v['status']=='DONE' for v in interrupted)
            or any(v.get('action')=='DROP' for v in interrupted)):
        return None
    buys = [o for o in orders if o['role']=='CELL_BUY' and o['status'] in PENDING]
    if any(o['status'] not in {'NEW','SUBMITTED'} or number(o.get('executed_quantity') or 0,'fill')>ZERO for o in buys):
        return None
    size = number(position['size'],'size')
    cap = inventory_cap(symbol)
    if size<number(symbol['initial_tp_reserve_quantity'],'TP reserve') or size+sum((number(o['quantity'],'quantity') for o in buys),ZERO)>cap:
        return None
    buys = [o for o in buys if not o.get('manual_price')]
    bid = number(book['b'][0][0],'bid');ask = number(book['a'][0][0],'ask')
    mark = number(position['markPrice'],'Mark');tick = number(tick,'tick')
    if not ZERO<bid<ask or tick<=ZERO:
        raise ValueError('There is no confirmed order book to complete the BUY transfer.')
    by_id = {str(o['id']):o for o in buys}
    result = []
    for item in interrupted:
        if item['status']!='ABORTED': continue
        local = by_id.get(item['id'])
        if local is None: continue  # Filled/retired sources belong to normal reconciliation.
        if (str(local.get('exchange_order_id'))!=item['exchange_id'] or local['order_link_id']!=item['link']
                or number(local['quantity'],'quantity')!=Decimal(item['quantity'])
                or number(local['price'],'BUY price')!=Decimal(item['before'])):
            return None
        target = Decimal(item['target'])
        if not Decimal(item['before'])<target<min(mark,bid): return None
        qty = Decimal(item['quantity'])
        response = _snap_up(max(Decimal(item['response']),_close_floor(
            max(target,number(position['avgPrice'],'average')),qty,
            number(symbol['min_net_profit_usdt'],'NET')*qty/number(symbol['quantity_per_cell'],'cell'),
            number(symbol['taker_fee_rate'],'taker'),number(symbol['maker_fee_rate'],'maker'))),tick)
        if response>=number(symbol['take_profit_price'],'TP'): return None
        result.append(dict(item,status='PLANNED',response=str(response),recovery=True))
    return result or None


def additional_order_ids(orders, batch_ids):
    """Trace exact stored ancestry, including re-entry and pause replacements."""
    allowed = set(map(str,batch_ids))
    marked = {str(o['id']) for o in orders if o.get('extra_buy_batch_id')
              and str(o['extra_buy_batch_id']) in allowed}
    while True:
        inherited = {str(o['id']) for o in orders
            if any(str(o.get(k)) in marked for k in ('paired_order_id','pause_replaces_id'))}
        if inherited <= marked: return marked
        marked |= inherited


def additional_move_risk(database,client,symbol,plan):
    """Read-only admission for all open BUYs at their proposed prices, no top-up."""
    from .grid_margin_return import snapshot, calculate
    from .exchange.grid_margin import stable
    base = snapshot(database,client,symbol,target_pct='3')
    native = {str(v[0]):v for v in base['inventory']['buys']}
    proposed = {str(v['exchange_id']):v for v in plan}
    if not set(proposed)<=set(native):
        raise ValueError('The additional BUY is not confirmed by an open order on the exchange.')
    orders = []
    for identity,(_,price,qty) in native.items():
        item = proposed.get(identity)
        if item and (Decimal(price)!=Decimal(item['before']) or Decimal(qty)!=Decimal(item['quantity'])):
            raise ValueError('Additional BUY changed before risk check.')
        orders.append(dict(orderId=identity,side='Buy',price=item['target'] if item else price,
            leavesQty=qty,reduceOnly=False,orderType='Limit',orderStatus='New'))
    p = next(v for v in client.position(symbol['symbol'])['list'] if v['symbol']==symbol['symbol'])
    if not stable(p,base['risk']):
        raise ValueError('The position changed before checking for additional BUY orders.')
    instrument = next(v for v in client.instrument_info(symbol['symbol'])['list'] if v['symbol']==symbol['symbol'])
    result = calculate(p,instrument,base['risk'],orders,base['taker'],target_pct='3')
    if Decimal(result['distanceAfterBuysPct'])<Decimal('3'):
        raise ValueError('Raising the additional BUY orders would leave less than 3% distance to liquidation after all open BUY orders fill; no margin is transferred.')
    return result


def _fresh_move_budget(worker,client,symbol,position,plan,tick):
    from .grid_budget_rebalance import rebalance_budget_margin
    with worker.database.connect() as c:
        initial = c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone()
    if not initial: return None
    proof = rebalance_budget_margin(worker.database,client,symbol,initial,position=position,dry_run=True)
    if not isinstance(proof,dict): return None
    fitted = fit_capital(plan,symbol,position,proof,tick)
    wallet = client.wallet_balance()
    available = available_usdt(client, wallet)
    if not fitted or number(available,'available')<fitted[3]+fitted[2]: return None
    return proof


def fit_capital(plan, symbol, position, proof, tick):
    """Require the full proposed move to fit proven capital; never clamp targets."""
    plan = [dict(v) for v in plan]
    leverage = number(symbol['leverage'],'leverage')
    rate = number(symbol['taker_fee_rate'],'taker')
    tick = number(tick,'tick')
    quantity = sum((Decimal(o['quantity']) for o in plan),ZERO)
    old_notional = sum((Decimal(o['before'])*Decimal(o['quantity']) for o in plan),ZERO)
    capital = Decimal(proof['capital']) + max(ZERO,Decimal(proof['actual_net']))
    def costs():
        notional = sum((Decimal(o['target'])*Decimal(o['quantity']) for o in plan),ZERO)
        # Proof also covers BUYs outside this amendment subset. Preserve those
        # reserves and add only the remaining amendments' collateral delta.
        reserve = Decimal(proof['buy_reserve'])+(notional-old_notional)/leverage
        fees = Decimal(proof['fee_reserve']) + (notional-old_notional)*rate
        return reserve,fees,Decimal(proof['wallet'])+reserve+fees-capital
    reserve,fees,shortage = costs()
    if shortage>0:
        return None
    return plan,reserve,fees,max(ZERO,reserve-Decimal(proof['buy_reserve']))


def drop_for_capital(plan, symbol, proof, available):
    """Remove one whole lowest logical BUY only if it funds the full remaining move.

    The configured BUY count is a floor. Splits at one target count as one cell.
    This is a proposal, never proof that cancellation has released any capital.
    """
    targets = sorted({Decimal(o['target']) for o in plan})
    if len(targets)<=buy_count(symbol):
        return None
    dropped = [dict(o, action='DROP', status='PLANNED') for o in plan
               if Decimal(o['target'])==targets[0]]
    kept = [o for o in plan if Decimal(o['target'])!=targets[0]]
    leverage = number(symbol['leverage'],'leverage')
    released = sum((Decimal(o['before'])*Decimal(o['quantity'])/leverage for o in dropped),ZERO)
    simulated = {**proof,'buy_reserve':str(max(ZERO,Decimal(proof['buy_reserve'])-released))}
    fitted = fit_capital(kept,symbol,{},simulated,'1')
    if not fitted or number(available,'available')+released<fitted[3]+fitted[2]:
        return None
    return dropped


def _cancel_lower_buys(worker, client, symbol, journal, plan):
    """Persist each cancellation once, confirm zero-fill terminal facts, then replan."""
    for item in plan:
        if item['status']=='DROPPED':
            continue
        local = dict(symbol=symbol['symbol'],order_link_id=item['link'],
                     exchange_order_id=item['exchange_id'],quantity=Decimal(item['quantity']))
        fact,filled = exact_buy_fact(local,buy_order_rows(client,symbol['symbol'],item['link']))
        if filled>ZERO:
            with worker.database.connect() as c:
                c.execute("UPDATE grid_orders SET status='NEW',updated_at=now() WHERE id=%s",(item['id'],))
            _save(worker.database,symbol,journal,'ABORTED',plan,
                  'The lower BUY filled before it could be moved. The shift stopped and the grid is managing the purchased quantity.')
            return True
        if fact['orderStatus'] in {'Cancelled','Deactivated'}:
            with worker.database.connect() as c:
                c.execute("UPDATE grid_orders SET status='BUY_TRAIL_CANCELLED',executed_quantity=0,updated_at=now() WHERE id=%s",(item['id'],))
            item['status']='DROPPED'
            _save(worker.database,symbol,journal,'PENDING',plan,'Lower BUY is removed; We check the remaining parts of the cell.')
            continue
        if item['status']=='SUBMITTING':
            _save(worker.database,symbol,journal,'UNCERTAIN',plan,
                  'Cancellation of the lowest BUY is not yet confirmed; the request is not resubmitted.')
            return True
        if (fact['orderStatus']!='New' or fact.get('timeInForce') not in {'GTX','PostOnly'}
                or fact.get('reduceOnly') is not False or Decimal(fact['price'])!=Decimal(item['before'])):
            _save(worker.database,symbol,journal,'ABORTED',plan,'The lower BUY has changed; cancellations and transfers have been stopped.')
            return True
        fresh = next((p for p in client.position(symbol['symbol']).get('list',[]) if p.get('symbol')==symbol['symbol']),{})
        if worker._buy_is_paused(symbol) or number(fresh.get('size') or 0,'size')!=number(symbol['initial_tp_reserve_quantity'],'reserve'):
            _save(worker.database,symbol,journal,'ABORTED',plan,'BUY cancellation stopped: the position changed or a pause was enabled.')
            return True
        item['status']='SUBMITTING'
        _save(worker.database,symbol,journal,'PENDING',plan,'We remove the excess lower BUY to raise the remaining ones within the budget.')
        with worker.database.connect() as c:
            c.execute("UPDATE grid_orders SET status='BUY_TRAIL_CANCEL_REQUESTED',updated_at=now() WHERE id=%s",(item['id'],))
        try:
            client.cancel_order(symbol['symbol'],order_id=item['exchange_id'])
        except Exception:
            _save(worker.database,symbol,journal,'UNCERTAIN',plan,'We are waiting for confirmation of the removal of the lower BUY; the request is not repeated.')
        return True
    _save(worker.database,symbol,journal,'REPLAN',plan,
          'The lowest BUY cell was canceled. Rechecking available funds before shifting the remaining orders.')
    return True


def _save(db, symbol, journal, status, plan, message):
    state = {'status':status,'message':message,'journalId':str(journal),
             'lowerBuy':str(min(Decimal(o['target']) for o in plan)),
             'upperBuy':str(max(Decimal(o['target']) for o in plan))}
    if status=='YIELDED':
        actual = [Decimal(o['target'] if o['status']=='DONE' else o['before']) for o in plan]
        state.update(lowerBuy=str(min(actual)),upperBuy=str(max(actual)))
    with db.connect() as c:
        c.execute('UPDATE grid_buy_trails SET status=%s,plan=%s,updated_at=now() WHERE id=%s',
                  (status,Jsonb(plan),journal))
        if status=='DONE' and not any(o.get('recovery') for o in plan):
            c.execute('UPDATE grid_run_symbols SET buy_trailing_floor=%s,downside_protection_state=NULL WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                      (Decimal(state['lowerBuy']),symbol['run_id'],symbol['symbol'],symbol['cycle_number']))
        c.execute('UPDATE grid_run_symbols SET buy_trailing_state=%s,updated_at=now() WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                  (Jsonb(state),symbol['run_id'],symbol['symbol'],symbol['cycle_number']))


def supervise(worker, client, symbol, position, *, single_for_reseed=False):
    if not symbol.get('buy_trailing_enabled') or getattr(client,'exchange','') not in {'BINANCE','BYBIT'}:
        return
    position = budget_position(client, position) if position else position
    if (symbol.get('auto_margin_state') or {}).get('status') in {'UNCERTAIN','VERIFYING'}:
        return
    from .grid_sell_reseed import pending_account as reseed_pending
    if reseed_pending(worker.database, symbol):
        return
    scope = (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])
    with worker.database.connect() as c:
        previous = c.execute("SELECT * FROM grid_buy_trails WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status IN ('PENDING','UNCERTAIN','REPLAN') ORDER BY created_at DESC LIMIT 1",scope).fetchone()
    if not allowed(symbol, 'shift_buy'):
        if not previous:
            return
        plan = previous['plan']
        # Resolve previously sent amendments by exact reads, never send a new
        # amend/cancel on a disabled policy. Retire only unsent intentions.
        for item in plan:
            if item['status'] == 'SUBMITTING':
                local = dict(symbol=symbol['symbol'],order_link_id=item['link'],
                    exchange_order_id=item['exchange_id'],quantity=Decimal(item['quantity']))
                fact, filled = exact_buy_fact(local, buy_order_rows(client,symbol['symbol'],item['link']))
                if (filled > 0 or fact['orderStatus'] in {'Filled','Cancelled','Deactivated','Rejected'}
                        or (item.get('action') != 'DROP' and number(fact['price'],'price') == Decimal(item['target']))):
                    item['status'] = 'DONE'
                    if item.get('action') == 'DROP':
                        with worker.database.connect() as c:
                            c.execute("UPDATE grid_orders SET status=%s,updated_at=now() WHERE id=%s",
                                ('NEW' if filled > 0 else 'BUY_TRAIL_CANCELLED',item['id']))
                else:
                    _save(worker.database,symbol,previous['id'],'UNCERTAIN',plan,'Shifts are disabled; We are waiting for confirmation of the previously submitted change.')
                    return
            elif item['status'] == 'PLANNED':
                item['status'] = 'ABORTED'
        _save(worker.database,symbol,previous['id'],'YIELDED',plan,'BUY shifts are disabled. Current requests have been saved.')
        return
    if previous and previous['status']=='REPLAN':
        _save(worker.database,symbol,previous['id'],'DROPPED',previous['plan'],
              'The extra lower BUY cell has been removed; We recalculate the transfer of the remaining ones.')
        return supervise(worker,client,symbol,position)
    if previous:
        journal,plan = previous['id'],previous['plan']
    else:
        if worker._buy_is_paused(symbol): return
        with worker.database.connect() as c:
            orders = c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',scope).fetchall()
            levels = c.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s',scope[:2]).fetchall()
            batches = c.execute('''SELECT b.id FROM grid_extra_buy_batches b
                WHERE b.run_id=%s AND b.symbol=%s AND b.cycle_number=%s AND b.cycle_generation=%s
                AND b.status IN ('DONE','ABORTED')
                AND NOT EXISTS (SELECT 1 FROM grid_lifebuoys l WHERE l.batch_id=b.id)''',
                (*scope,symbol['cycle_generation'])).fetchall()
        added = additional_order_ids(orders,[b['id'] for b in batches])
        orders = [dict(o,additional_trailing_eligible=str(o['id']) in added) for o in orders]
        instrument = next(v for v in client.instrument_info(symbol['symbol'])['list'] if v['symbol']==symbol['symbol'])
        book = client.orderbook(symbol['symbol'],limit=1)
        with worker.database.connect() as c:
            interrupted = c.execute("SELECT * FROM grid_buy_trails WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status='ABORTED' ORDER BY created_at DESC LIMIT 1",scope).fetchone()
        plan = recovery_plan(symbol,position,orders,interrupted['plan'],book,instrument['priceFilter']['tickSize']) if interrupted else None
        if not plan:
            plan = plan_ladder(symbol,position,orders,levels,book,instrument['priceFilter']['tickSize'])
        if not plan:
            plan = plan_ladder(symbol,position,orders,levels,book,instrument['priceFilter']['tickSize'],additional_only=True)
        if not plan: return
        risk_check = additional_move_risk(worker.database,client,symbol,plan) if any(v.get('additionalTrailing') for v in plan) else None
        # Existing exact cycle cash/inventory proof, read-only: no transfer here.
        from .grid_budget_rebalance import rebalance_budget_margin
        with worker.database.connect() as c:
            initial = c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s',scope).fetchone()
        if not initial: return
        proof = rebalance_budget_margin(worker.database,client,symbol,initial,position=position,dry_run=True)
        if not isinstance(proof,dict): return
        tick = instrument['priceFilter']['tickSize']
        wallet = client.wallet_balance()
        available = available_usdt(client, wallet)
        fitted = fit_capital(plan,symbol,position,proof,tick)
        dropping = None
        if not fitted or number(available,'available')<fitted[3]+fitted[2]:
            dropping = None if any(v.get('recovery') for v in plan) else drop_for_capital(plan,symbol,proof,available)
            if not dropping:
                with worker.database.connect() as c:
                    c.execute('UPDATE grid_run_symbols SET buy_trailing_state=%s WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                        (Jsonb({'status':'WAITING_FUNDS','message':'There are not enough funds to raise BUY. We save the specified number of BUY cells and position margin.'}),*scope))
                return
        if dropping:
            plan = dropping
            new_reserve,fees,extra = ZERO,ZERO,ZERO
        else:
            plan,new_reserve,fees,extra = fitted
        native = client.open_orders_for_symbol(symbol['symbol']).get('list') or []
        owned = {str(o['exchange_order_id']) for o in orders if o.get('exchange_order_id')}
        if any(str(o['orderId']) not in owned for o in native): return
        journal = str(uuid.uuid4())
        with worker.database.connect() as c:
            c.execute("INSERT INTO grid_buy_trails(id,run_id,symbol,cycle_number,status,plan,proof,created_at) VALUES (%s,%s,%s,%s,'PENDING',%s,%s,clock_timestamp())",(journal,*scope,Jsonb(plan),Jsonb(json.loads(json.dumps({**proof,'additionalRisk':risk_check,'proposedBuyMargin':new_reserve,'proposedFeeReserve':fees,'availableUsdt':available},default=str)))))
    if plan and plan[0].get('action')=='DROP':
        return _cancel_lower_buys(worker,client,symbol,journal,plan)
    # An older ladder may already have confirmed moves. Reconcile any sent
    # amendment first, but never send another just to finish the whole ladder.
    if (single_for_reseed and any(v['status']=='DONE' for v in plan)
            and not any(v['status']=='SUBMITTING' for v in plan)):
        yield_for_sell(worker,client,symbol)
        return
    for item in plan:
        if item['status'] in {'DONE','REJECTED','ABORTED'}: continue
        local = dict(symbol=symbol['symbol'],order_link_id=item['link'],exchange_order_id=item['exchange_id'],quantity=Decimal(item['quantity']))
        facts = buy_order_rows(client,symbol['symbol'],item['link'])
        fact,filled = exact_buy_fact(local,facts)
        if filled>0 or fact['orderStatus'] not in {'New','PartiallyFilled'}:
            # A fill wins the race. Bind its SELL target to the actually observed BUY price.
            price = number(fact['price'],'accepted price')
            if price==Decimal(item['target']):
                with worker.database.connect() as c:
                    c.execute('UPDATE grid_orders SET price=%s,response_price=%s WHERE id=%s',(price,Decimal(item['response']),item['id']))
            item['status']='ABORTED'
            for other in plan:
                if other['status']=='PLANNED': other['status']='ABORTED'
            _save(worker.database,symbol,journal,'ABORTED',plan,'BUY filled or was canceled during the shift. No further upward shift is performed.')
            return
        if number(fact['price'],'accepted price')==Decimal(item['target']):
            with worker.database.connect() as c:
                c.execute('UPDATE grid_orders SET price=%s,response_price=%s,updated_at=now() WHERE id=%s',
                          (Decimal(item['target']),Decimal(item['response']),item['id']))
            item['status']='DONE'
            _save(worker.database,symbol,journal,'PENDING',plan,'Raising the BUY ladder; quantity and TP are preserved.')
            if single_for_reseed:
                yield_for_sell(worker,client,symbol)
                return
            continue
        if item['status']=='SUBMITTING':
            _save(worker.database,symbol,journal,'UNCERTAIN',plan,'We are waiting for confirmation of the BUY transfer; the request is not repeated.')
            return
        if number(fact['price'],'accepted price')!=Decimal(item['before']):
            for other in plan:
                if other['status']=='PLANNED': other['status']='ABORTED'
            _save(worker.database,symbol,journal,'ABORTED',plan,'The BUY price is changed outside of the transfer; We are waiting for the orders to be reconciled.')
            return
        fresh = next((p for p in client.position(symbol['symbol']).get('list',[]) if p.get('symbol')==symbol['symbol']),{})
        if worker._buy_is_paused(symbol) or (not item.get('recovery') and number(fresh.get('size') or 0,'size')!=number(symbol['initial_tp_reserve_quantity'],'reserve')):
            for other in plan:
                if other['status']=='PLANNED': other['status']='ABORTED'
            _save(worker.database,symbol,journal,'ABORTED',plan,'The shift stopped: the position changed or BUY was paused.')
            return
        if fact.get('timeInForce') not in {'GTX','PostOnly'} or fact.get('reduceOnly') is not False:
            raise ValueError('A BUY transfer requires a confirmed PostOnly without reduceOnly.')
        book = client.orderbook(symbol['symbol'],limit=1)
        if Decimal(item['target'])>=number(book['a'][0][0],'ask'):
            for other in plan:
                if other['status']=='PLANNED': other['status']='ABORTED'
            _save(worker.database,symbol,journal,'ABORTED',plan,'The price returned to BUY; The transfer has stopped.')
            return
        if item.get('recovery'):
            remaining = [v for v in plan if v['status']=='PLANNED']
            proof = _fresh_move_budget(worker,client,symbol,fresh,remaining,
                                      client.instrument_info(symbol['symbol'])['list'][0]['priceFilter']['tickSize'])
            if not proof:
                _save(worker.database,symbol,journal,'PENDING',plan,
                      'Completion of the BUY transfer awaits a confirmed budget; The position margin is preserved.')
                return
            if item.get('additionalTrailing'):
                item['additionalRiskCheck'] = additional_move_risk(worker.database,client,symbol,remaining)
            # A changed average may raise the future SELL floor. Freeze that floor
            # before amendment; actual source fills still use exact fee checks.
            qty = Decimal(item['quantity'])
            tick = client.instrument_info(symbol['symbol'])['list'][0]['priceFilter']['tickSize']
            response = _snap_up(max(Decimal(item['response']),_close_floor(
                max(Decimal(item['target']),number(fresh['avgPrice'],'average')),qty,
                number(symbol['min_net_profit_usdt'],'NET')*qty/number(symbol['quantity_per_cell'],'cell'),
                number(symbol['taker_fee_rate'],'taker'),number(symbol['maker_fee_rate'],'maker'))),Decimal(tick))
            if response>=number(symbol['take_profit_price'],'TP'):
                _save(worker.database,symbol,journal,'PENDING',plan,'Completion of the transfer BUY waits for a safe SELL price below TP.')
                return
            item['response']=str(response)
            latest = next((p for p in client.position(symbol['symbol']).get('list',[]) if p.get('symbol')==symbol['symbol']),{})
            if fingerprint(latest) != fingerprint(fresh):
                _save(worker.database,symbol,journal,'PENDING',plan,'The position changes; repeat checking the remaining BUY orders.')
                return
        worker._assert_new_live_exposure_enabled(symbol['run_id'])
        with worker.database.connect() as c:
            c.execute('UPDATE grid_orders SET response_price=%s WHERE id=%s',(Decimal(item['response']),item['id']))
        item['status']='SUBMITTING'
        _save(worker.database,symbol,journal,'PENDING',plan,'Checking the BUY transfer; No duplicate requests are created.')
        try:
            client.amend_order(symbol['symbol'],order_id=item['exchange_id'],price=item['target'])
        except Exception as exc:
            if getattr(exc,'rejected',False) or getattr(exc,'not_sent',False):
                item['status']='REJECTED'
                for other in plan:
                    if other['status']=='PLANNED': other['status']='ABORTED'
                _save(worker.database,symbol,journal,'REJECTED',plan,'The exchange rejected the transfer of BUY; the original orders are reconciled.')
            else:
                _save(worker.database,symbol,journal,'UNCERTAIN',plan,'We are waiting for confirmation of the BUY transfer; the request is not repeated.')
            return
        # Read acknowledgement on next pass, before touching any further BUY.
        return
    _save(worker.database,symbol,journal,'DONE',plan,
          'Additional BUY orders were moved closer to the market; the original grid, SELL and TP are preserved.' if any(v.get('additionalTrailing') for v in plan)
          else 'The interrupted BUY transfer is completed; the purchased volume remains in SELL and TP.' if any(v.get('recovery') for v in plan)
          else 'BUY ladder raised within budget; step, quantity and TP are preserved.')


def reserves_pending(database, symbol):
    """Don't transfer released collateral to the position while a move is pending."""
    with database.connect() as c:
        return bool(c.execute("SELECT 1 FROM grid_buy_trails WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status IN ('PENDING','UNCERTAIN','REPLAN') LIMIT 1",
                              (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone())


def yield_for_sell(worker, client, symbol):
    """Yield unsent moves only after exact confirmation of any sent amendment.

    Caller holds the run lock. No exchange writes, cancellation or retry here.
    Unknown amendments and pending cancellation plans remain blocking.
    """
    scope = (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])
    with worker.database.connect() as c:
        journal = c.execute("SELECT * FROM grid_buy_trails WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status IN ('PENDING','UNCERTAIN','REPLAN') ORDER BY created_at DESC LIMIT 1",scope).fetchone()
    if not journal:
        return True
    plan = journal['plan']
    if journal['status']=='REPLAN' or any(v.get('action')=='DROP' for v in plan):
        return False
    for item in plan:
        if item['status']!='SUBMITTING':
            continue
        local = dict(symbol=symbol['symbol'],order_link_id=item['link'],
                     exchange_order_id=item['exchange_id'],quantity=Decimal(item['quantity']))
        fact, filled = exact_buy_fact(local,buy_order_rows(client,symbol['symbol'],item['link']))
        if (filled != ZERO or fact['orderStatus']!='New'
                or number(fact['price'],'accepted price')!=Decimal(item['target'])
                or fact.get('timeInForce') not in {'GTX','PostOnly'}
                or fact.get('reduceOnly') is not False):
            return False
        with worker.database.connect() as c:
            c.execute('UPDATE grid_orders SET price=%s,response_price=%s,updated_at=now() WHERE id=%s',
                      (Decimal(item['target']),Decimal(item['response']),item['id']))
        item['status']='DONE'
    for item in plan:
        if item['status']=='PLANNED':
            item['status']='ABORTED'
    _save(worker.database,symbol,journal['id'],'YIELDED',plan,
          'The sent transfer BUY is confirmed; the remaining transfers are postponed in order to restore SELL.')
    return True
