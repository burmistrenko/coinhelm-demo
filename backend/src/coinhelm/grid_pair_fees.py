"""Exact opening costs and fresh closing-fee admission for signed Grid pairs."""
from decimal import Decimal
from .grid_ledger import Scope, number, LedgerError
from .grid_cycle_economics import _executions
from .exchange.grid_economics import grid_execution_fees
from .multi_grid import _snap_down, _snap_up


def source_order(database, run, order):
    current, seen = order, set()
    with database.connect() as db:
        while current.get('parent_id'):
            identity = str(current['parent_id'])
            if identity in seen: raise LedgerError('Duplicate Grid pair source.')
            seen.add(identity)
            current = db.execute('SELECT * FROM neutral_grid_orders WHERE id=%s AND run_id=%s',
                                 (current['parent_id'], run['id'])).fetchone()
            if not current or current['interval_index'] != order['interval_index']:
                raise LedgerError('The Grid pair source is unconfirmed.')
            if current['side'] != order['side'] and current['status'] == 'FILLED':
                return current
            if current['side'] != order['side'] and (current['status'] not in {'CANCELLED','REJECTED'} or number(current.get('executed_quantity') or '0','partial source')>0):
                raise LedgerError('The opening side of the pair has not filled yet.')
        if current.get('partial_source_id'):
            # Neutral closing slice: its source is the partially filled opening.
            source = db.execute('SELECT * FROM neutral_grid_orders WHERE id=%s AND run_id=%s',
                                (current['partial_source_id'], run['id'])).fetchone()
            if (not source or source['interval_index'] != order['interval_index'] or source['side'] == order['side']
                    or number(source.get('executed_quantity') or '0','partial source') < number(current['partial_endpoint'],'endpoint')):
                raise LedgerError('The source of the partial close is not confirmed.')
            return source
        if run['plan'].get('gridType') == 'SHORT' and order['side'] == 'Buy' and current['leg'] == 0:
            entries = db.execute("SELECT * FROM neutral_grid_orders WHERE run_id=%s AND kind='ENTRY'", (run['id'],)).fetchall()
            if len(entries) == 1: return entries[0]
    raise LedgerError('No confirmed opening fill for the Grid pair.')


def source_cost(database, client, run, order):
    if run['plan'].get('neutralEightRestore') and (order.get('proof') or {}).get('_neutralInventory',{}).get('restoreEight'):
        from .grid_neutral_eight_restore import source_cost as restored_cost
        return restored_cost(database,client,run,order)
    source = source_order(database, run, order)
    q = number(order['quantity'], 'closing quantity')
    from .grid_neutral_partial import enabled as partial_enabled
    if source['status'] != 'FILLED' and partial_enabled(run['plan']):
        return _partial_source_cost(client, run, source, q)
    total = number(source['executed_quantity'], 'opening quantity')
    if (source['status'] != 'FILLED' or not source.get('exchange_order_id') or total <= 0
            or total != number(source['quantity'], 'full opening quantity') or not 0 < q <= total):
        raise LedgerError('The opening order quantity is not fully confirmed.')
    scope = Scope(run['exchange'], str(run['exchange_connection_id']), str(run['id']), run['symbol'], int(run['short_cycle_number']))
    start, end = int(source['created_at'].timestamp()*1000), client._clock_ms()
    cache = vars(client).get('_pair_source_fills', {})
    client._pair_source_fills = cache
    key = (scope, str(source['exchange_order_id']))
    if key not in cache:
        # Reuse only a complete snapshot that already proves the full immutable
        # source quantity. Never cache a mutable open-order quantity or a rate.
        history_cache=vars(client).get('_pair_source_history')
        history=None
        if history_cache and history_cache[0]==scope and history_cache[1]<=start:
            candidate=history_cache[2]
            own_rows=[r for r in candidate['list'] if str(r.get('orderId'))==key[1]]
            quantity_key='qty' if scope.exchange=='BINANCE' else 'execQty'
            if sum((number(r.get(quantity_key),'cached source quantity') for r in own_rows),Decimal(0))==total:
                history=candidate
        if history is None:
            history = client.execution_history_window(run['symbol'], start_ms=start, end_ms=end)
            if history.get('historyComplete') is True:
                client._pair_source_history=(scope,start,history)
        own = {**history, 'list': [r for r in history['list'] if str(r.get('orderId')) == key[1]]}
        fills, raw = _executions(scope, [source], own, start, end)
        if not fills or sum((f.quantity for f in fills.values()), Decimal(0)) != total:
            raise LedgerError('Opening order fills do not confirm the quantity.')
        cache[key] = fills, raw
    fills, raw = cache[key]
    fees, _, _ = grid_execution_fees(scope, client, fills, raw)
    quote = sum((f.quote_quantity for f in fills.values()), Decimal(0))
    return quote / total, fees * q / total


def _partial_source_cost(client, run, source, q):
    """Exact fills of a partially executed opening; never cached (mutable)."""
    if not source.get('exchange_order_id') or q <= 0:
        raise LedgerError('The partially filled source order is not confirmed.')
    scope = Scope(run['exchange'], str(run['exchange_connection_id']), str(run['id']), run['symbol'], int(run['short_cycle_number']))
    start, end = int(source['created_at'].timestamp()*1000), client._clock_ms()
    history = client.execution_history_window(run['symbol'], start_ms=start, end_ms=end)
    if history.get('historyComplete') is not True:
        raise LedgerError('The fill history of the partially filled order is incomplete.')
    own = {**history, 'list': [r for r in history['list'] if str(r.get('orderId')) == str(source['exchange_order_id'])]}
    # The resting source can execute further between reads: compare the native
    # total against the journal as a lower bound instead of strict equality.
    fills, raw = _executions(scope, [{**source, 'executed_quantity': None}], own, start, end)
    total = sum((f.quantity for f in fills.values()), Decimal(0))
    if not fills or total < q or total < number(source['executed_quantity'], 'filled'):
        raise LedgerError('The fills of the partially filled order do not confirm the quantity.')
    fees, _, _ = grid_execution_fees(scope, client, fills, raw)
    quote = sum((f.quote_quantity for f in fills.values()), Decimal(0))
    return quote / total, fees * q / total


def closing_bound(side, price, quantity, opening_fee, closing_rate, minimum, tick):
    if not 0 <= closing_rate < 1 or quantity <= 0 or minimum < 0 or tick <= 0:
        raise LedgerError('Pair costs and minimum profit are unconfirmed.')
    if side == 'Buy':
        return _snap_down((price*quantity-opening_fee-minimum)/(quantity*(1+closing_rate)), tick)
    if side == 'Sell':
        return _snap_up((price*quantity+opening_fee+minimum)/(quantity*(1-closing_rate)), tick)
    raise LedgerError('The closing side is unconfirmed.')


def required_price(database, client, run, order, maker):
    price, paid = source_cost(database, client, run, order)
    from .grid_pair_step import enabled as source_step_enabled, target as source_step_target
    if source_step_enabled(run['plan']):
        from .grid_pair_step import initial_ladder, initial_steps
        source = source_order(database, run, order)
        recovery = run['plan'].get('initialLadderRecoveredSources', {}).get(str(source['id']))
        if recovery is not None:
            from .grid_pair_step import checked_target
            return checked_target(recovery,price,number(order['quantity'],'closing quantity'),paid,maker,
                run['plan']['config'].get('minNetProfitUsdt') or 0,direction=-1)
        steps = initial_steps(run['plan'], order['interval_index'], direction=-1) if source['kind']=='ENTRY' and initial_ladder(run['plan']) else 1
        return source_step_target(price, run['plan']['stepPct'], run['plan']['priceTick'], order['quantity'],
            paid, maker, run['plan']['config'].get('minNetProfitUsdt') or 0, direction=-1, steps=steps)
    minimum=number(run['plan']['config'].get('minNetProfitUsdt') or '0','minimum')
    from .grid_neutral_partial import enabled as partial_enabled
    if ((order.get('proof') or {}).get('_neutralInventory',{}).get('restoreEight')
            or (partial_enabled(run['plan']) and number(order['quantity'],'volume') < number(run['plan']['quantity'],'cell'))):
        # Proportional minimum NET for a part of a cell.
        minimum*=number(order['quantity'],'volume')/number(run['plan']['quantity'],'cell')
    return closing_bound(order['side'], price, number(order['quantity'],'volume'), paid, maker,
                         minimum,
                         number(run['plan']['priceTick'],'tick'))


def guard_resting(worker, client, run, orders, position, opened):
    """Repair eligible unfilled paired closes via existing durable amend journal.

    Never moves TP/SL, quantities or opening intentions. Partial/unknown native
    states fail closed and retain the journal instead of replaying amendments.
    """
    from .grid_neutral import fee_facts, order_fact, NeutralFundsPending
    from .grid_directional_strategy import paired
    from .grid_short import is_short
    from .grid_neutral_partial import enabled as partial_enabled
    short = is_short(run['plan'])
    if short and not paired(run['plan']): return False
    if any(o.get('pending_price') is not None for o in orders): return False
    selected = [o for o in orders if o['kind']=='CELL' and o['status']=='OPEN'
                and ((short and o['side']=='Buy') or (not short and o['leg'] % 2 == 1))]
    if not selected: return False
    cache=getattr(worker,'_pair_fee_source_cache',{})
    worker._pair_fee_source_cache=cache
    client._pair_source_fills=cache
    fee = fee_facts(client, run['plan']['config'], run['trading_mode'])
    maker = max(number(fee['makerFeeRate'],'maker'), number(run['plan']['makerFeeRate'],'saved maker'))
    for order in selected:
        native = order_fact({**order,'symbol':run['symbol']},opened,run['plan'])
        if (order.get('proof') or {}).get('ownerAmended'):
            continue  # Owner-amended on the exchange: never re-priced by the grid.
        executed = number(order.get('executed_quantity') or '0','fill')
        if native and executed != 0 and partial_enabled(run['plan']):
            # a partially filled close is a normal state
            # under the partial-fill rule. It keeps its confirmed price and is never
            # amended; only other closes are checked. Plans without the rule keep
            # the old fail-closed hold.
            continue
        if not native or executed != 0:
            raise NeutralFundsPending('The closing pair needs fill reconciliation; new cells are blocked.')
        try:
            bound = required_price(worker.database,client,run,order,maker)
        except ValueError as exc:
            from .grid_pair_step import enabled as source_step_enabled
            if source_step_enabled(run['plan']):
                raise NeutralFundsPending(str(exc)) from exc
            raise
        before = number(order['price'],'price')
        from .grid_pair_step import enabled as source_step_enabled
        strict = source_step_enabled(run['plan'])
        safe = before == bound if strict else before <= bound if order['side']=='Buy' else before >= bound
        if safe: continue
        tick = number(run['plan']['priceTick'],'tick')
        from .grid_adaptive_ladder import free_buy_price,free_sell_price,step_size
        spacing = step_size([{'price':v} for v in run['plan']['prices']])
        occupied = [number(v,'adjacent price') for o in orders if o['id']!=order['id'] and o['side']==order['side']
                    and o['kind']=='CELL' and o['status'] not in {'FILLED','CANCELLED','REJECTED'}
                    for v in (o['price'],o.get('pending_price')) if v is not None]
        target = bound if strict else (free_buy_price if order['side']=='Buy' else free_sell_price)(bound,spacing,occupied,tick)
        book=client.orderbook(run['symbol'],limit=1)
        if (target<=0 or (order['side']=='Buy' and target>=number(book['a'][0][0],'ask'))
                or (order['side']=='Sell' and target<=number(book['b'][0][0],'bid'))):
            raise NeutralFundsPending('The pair fee correction is waiting for a passive price.')
        tps=[o for o in orders if o['kind']=='TP' and o['status']=='OPEN']
        if short and (target<=number(run['plan']['takeProfitPrice'],'TP') or any(target<=number(o['price'],'native TP') for o in tps)):
            raise NeutralFundsPending('The pair minimum with actual fees does not fit before TP.')
        if not short and not number(run['plan']['prices'][0],'lower boundary') <= target <= number(run['plan']['prices'][-1],'upper boundary'):
            raise NeutralFundsPending('The Neutral pair minimum including fees does not fit the saved range.')
        instrument=client.instrument_info(run['symbol'])['list'][0]
        if target*number(order['quantity'],'volume')<number(instrument['lotSizeFilter']['minNotionalValue'],'min notional'):
            raise NeutralFundsPending('The fee-adjusted price is below the exchange minimum.')
        response = order['response_price'] or run['plan']['prices'][order['interval_index']+1 if order['side']=='Buy' else order['interval_index']]
        if short and str(source_order(worker.database,run,order)['id']) in run['plan'].get('initialLadderRecoveredSources',{}):
            response = run['plan']['prices'][order['interval_index']+1]
        from .grid_short_shift import amend
        return bool(amend(worker,client,run,position,opened,dict(id=str(order['id']),nativeId=str(order['exchange_order_id']),
            before=str(before),target=str(target),response=str(response),
            quantity=str(order['quantity']),pairClosePolicy=run['plan'].get('pairClosePolicy'),sourceStepPct=run['plan'].get('stepPct'),feeSource=fee['source'],minimumNet=str(run['plan']['config'].get('minNetProfitUsdt') or '0')),fee_guard=True))
    return False


def repair_initial_openings(worker, client, run, orders, opened):
    """Finish only explicitly journaled opening repairs, without market sends."""
    from .grid_neutral import order_fact, journal, cancel_for_reconciliation
    targets = run['plan'].get('initialLadderOpeningRepairs', {})
    for order in orders:
        if str(order['id']) not in targets or order['status'] in {'FILLED','CANCELLED','REJECTED'}:
            continue
        if order['status']!='OPEN' or order.get('pending_price') is not None or order['cancel_sent']:
            return True
        if (order['side']!='Sell' or order['kind']!='CELL' or order['executed_quantity']!=0
                or not order_fact({**order,'symbol':run['symbol']},opened,run['plan'])):
            raise ValueError('Moving the initial SELL requires exact reconciliation with no partial fill.')
        with worker.database.connect() as db:
            claimed=db.execute("UPDATE neutral_grid_orders SET cancel_sent=true WHERE id=%s AND status='OPEN' AND NOT cancel_sent AND executed_quantity=0 RETURNING id",(order['id'],)).fetchone()
            if not claimed:return True
            journal(db,run['id'],'INITIAL_LADDER_OPENING_CANCEL',dict(orderId=str(order['id']),nativeId=order['exchange_order_id'],target=targets[str(order['id'])]))
        cancel_for_reconciliation(worker,client,run,order,order['exchange_order_id'])
        return True
    return False
