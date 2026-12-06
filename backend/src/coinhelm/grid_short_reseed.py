"""Owner-enabled SHORT mirror: one complete FOK SELL, then a normal closing BUY.

The last TP lot is never borrowed. Existing waiting opening identity is reused,
so the operation cannot silently enlarge the strategy's inventory limit.
"""
from decimal import Decimal, ROUND_DOWN
import hashlib
import json

from psycopg.types.json import Jsonb

from .trading_budget import amount as number, grid_capital, POLICY

TERMINAL = {'FILLED', 'CANCELLED', 'REJECTED'}


def state(database, run, status, message, **facts):
    value = dict(status=status, message=message, **facts)
    with database.connect() as db:
        db.execute('UPDATE neutral_grid_runs SET short_reseed_state=%s WHERE id=%s',
                   (Jsonb(value), run['id']))
    return value


def set_policy(database, account, identity, enabled):
    from .grid_neutral import journal, allowed
    allowed(account)
    with database.connect() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(identity),))
        row = db.execute("""UPDATE neutral_grid_runs SET
            plan=jsonb_set(plan,'{config,extraBuyEnabled}',%s),short_reseed_state='{}'::jsonb
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s AND status='RUNNING'
              AND plan->>'gridType'='SHORT' RETURNING id""",
            (Jsonb(enabled), identity, account['user_id'], account['id'])).fetchone()
        if not row:
            raise ValueError('The SHORT state has changed. Update your card.')
        journal(db, identity, 'SHORT_RESEED_POLICY', dict(enabled=enabled))
    return {'ok': True}


def quote(run, orders, position, opened, instrument, book, maker, taker, risk, available):
    from .grid_neutral import order_fact
    from .grid_short import validate_opening_closes, closing_buy_price, closing_ceiling
    from .grid_adaptive_ladder import step_size
    from .grid_balanced_budget import window

    plan = run['plan']; q = number(plan['quantity']); size = number(position['size'])
    if (plan.get('gridType') != 'SHORT' or plan.get('budgetAllocation') != POLICY
            or position.get('side') != 'Sell' or str(position.get('positionIdx')) != '0'
            or size != q or number(position['leverage']) != number(plan['leverage'])):
        raise ValueError('Only the last TP lot of a confirmed SHORT is needed.')
    live = [o for o in orders if o['status'] not in TERMINAL]
    if any(o.get('pending_price') is not None or o.get('cancel_sent')
           or o['status'] not in {'WAITING', 'OPEN'} for o in live):
        raise ValueError('First, we confirm previously submitted orders.')
    if any(o['kind'] == 'CELL' and o['side'] == 'Buy' for o in live):
        raise ValueError('A regular closing BUY has not yet been completed.')
    tps = [o for o in live if o['kind'] == 'TP']
    if len(tps) != 1 or tps[0]['status'] != 'OPEN':
        raise ValueError('First, we confirm the individual TP of the last lot.')
    tp = tps[0]
    if number(tp['quantity']) != q or number(tp['executed_quantity']) != 0:
        raise ValueError('TP is already filling or its quantity differs from the final lot.')
    # Admission follows the confirmed native target, including a separately
    # edited position-relative TP. Never substitute an obsolete plan target.
    plan = {**plan, 'takeProfitPrice': str(tp['price'])}
    if not isinstance(opened, list):
        raise ValueError('The list of exchange orders has not been confirmed.')
    by_id = {str(o['exchange_order_id']): o for o in live if o.get('exchange_order_id')}
    for native in opened:
        own = by_id.get(str(native.get('orderId')))
        if not own or not order_fact({**own, 'symbol': run['symbol']}, [native], plan):
            raise ValueError('There is an unconfirmed or third-party order.')
    physical = [o for o in live if o['status'] == 'OPEN']
    if len(physical) != len(opened) or any(not order_fact({**o, 'symbol': run['symbol']}, opened, plan) for o in physical):
        raise ValueError('First, you need a complete reconciliation of existing orders.')
    pending = [o for o in live if o['kind'] == 'CELL' and o['side'] == 'Sell'
               and o['status'] == 'WAITING' and number(o['quantity']) == q]
    if not pending:
        raise ValueError('There is no free opening interval in the grid limit.')
    source = min(pending, key=lambda o: (number(o['price']), str(o['id'])))
    bid, depth = map(number, book['b'][0][:2]); ask = number(book['a'][0][0])
    tick = number(instrument['priceFilter']['tickSize']); lot = instrument['lotSizeFilter']
    if not 0 < bid < ask or depth < q or bid % tick:
        raise ValueError('There is no full volume of one cell for a confirmed bid.')
    if (q % number(lot['qtyStep']) or q < number(lot['minOrderQty'])
            or q > number(lot['maxOrderQty']) or bid*q < number(lot['minNotionalValue'])):
        raise ValueError('The additional cell does not pass exchange limits.')
    # A new cell is meaningful after the market has left the nearest resting
    # opening by at least the existing Grid step. Never sell through a peer.
    step = step_size([dict(price=p) for p in plan['prices']])
    sells = [o for o in physical if o['kind'] == 'CELL' and o['side'] == 'Sell']
    from .grid_replenishment import closing_target, opening_room
    if not opening_room(bid, [o['price'] for o in sells], step, direction=-1):
        raise ValueError('A regular SELL is already close to the market; no additional entry needed.')
    if size + q + sum((number(o['quantity'])-number(o['executed_quantity']) for o in sells), Decimal(0)) > number(plan['maxPositionQty']):
        raise ValueError('There is no room for one cell in the SHORT volume limit.')
    average = (number(position['avgPrice'])*size + bid*q)/(size+q)
    # The response must satisfy BOTH the source FOK pair and the resulting
    # position average. This prevents a profitable old position hiding a new
    # losing pair when replenishing below its average.
    from .grid_directional_strategy import paired
    base = closing_target(bid, average, q, step, plan['config'].get('minNetProfitUsdt') or '0',
        maker, taker, tick, direction=-1, paired=paired(plan))
    from .grid_pair_step import enabled as source_step_enabled, quoted
    if source_step_enabled(plan):
        base = quoted(bid, plan['stepPct'], tick, q, maker, taker,
            plan['config'].get('minNetProfitUsdt') or '0', direction=-1)
    if base<=number(tp['price']):
        raise ValueError(f"There is no room for a new cell before TP {tp['price']} USDT: after SELL on {bid} USDT, a response BUY with a step {step} is needed no higher than {base} USDT. We are waiting for the right price; The last TP lot is saved entirely.")
    response = closing_buy_price(plan, average, q, base, [], maker, taker, source_price=bid)
    if response*q < number(lot['minNotionalValue']):
        raise ValueError('The response BUY is below the exchange minimum.')
    candidate = dict(id=str(source['id']), target=str(bid), quantity=str(q), response=str(response))
    proposal = [candidate] + [dict(id=str(o['id']), target=str(o['price']),
        quantity=str(number(o['quantity'])-number(o['executed_quantity'])),
        response=str(o['response_price'] or number(o['price'])-step)) for o in sorted(sells, key=lambda o: number(o['price']))]
    # Every extant native commitment remains in the adverse-prefix proof.
    check = lambda selected: validate_opening_closes(plan, number(position['avgPrice']), size, [], selected, maker, taker)
    fitted = window(position, instrument, risk, proposal, taker, number(plan['budget']),
                    closing_check=check, allow_addition=True)
    if fitted['count'] != len(proposal):
        raise ValueError(fitted.get('deferredReason') or 'One cell and all active SELL orders do not fit into the budget.')
    addition = number(fitted['addition'])
    cost = grid_capital(q*bid, plan['leverage'], maker, taker)
    if available is None or number(available) < cost + addition:
        raise ValueError('Free USDT after reserves is not enough for the cell and its protection.')
    return dict(orderId=str(source['id']), price=str(bid), response=str(response), quantity=str(q),
        addition=str(addition), capital=str(fitted['capital']), nativeTpId=str(tp['exchange_order_id']),
        tpPrice=str(tp['price']), tpQuantity=str(q), step=str(step),
        positionKey={k:str(position[k]) for k in ['size','avgPrice','leverage','liqPrice']},
        openingIds=sorted(str(o['exchange_order_id']) for o in sells))


def restore_after_zero(db, run, order):
    """A proven cancelled FOK becomes a distinct passive intent, never replay."""
    from .grid_neutral import intent, journal
    proof = db.execute("""SELECT proof FROM neutral_grid_events
        WHERE run_id=%s AND event_type='SHORT_RESEED_SEND' AND proof->>'orderId'=%s
        ORDER BY created_at DESC LIMIT 1""", (run['id'], str(order['id']))).fetchone()
    if not proof:
        return False
    old = proof['proof']
    intent(db,run['id'],order['interval_index'],order['leg'],'Sell',old['originalPrice'],order['quantity'],
        parent=order['id'],attempt=order['attempt']+1,response_price=old['originalResponse'])
    journal(db,run['id'],'SHORT_RESEED_ZERO_CONFIRMED',dict(orderId=str(order['id'])))
    db.execute('UPDATE neutral_grid_runs SET short_reseed_state=%s WHERE id=%s',
        (Jsonb(dict(status='WAITING',message='FOK did not fill. TP is preserved; the ordinary SELL cell was restored.',
                    lastAttemptKey=old['attemptKey'])),run['id']))
    return True


def supervise(worker, client, run, orders, data, opened):
    from .grid_neutral import native_position, fee_facts, entry_enabled, entry_account, journal
    from .exchange.grid_margin import risk_facts, stable, neutral_margin_collateral
    from .grid_neutral_portfolio import spendable
    from .multi_grid import _free_usdt
    if run['plan'].get('gridType') != 'SHORT' or run['status'] != 'RUNNING':
        return False
    if any(o['kind']=='CELL' and o.get('time_in_force')=='FOK' and o['status'] not in TERMINAL for o in orders):
        state(worker.database,run,'VERIFYING','We check the additional SELL against the exact order; We do not send repeats.')
        return True
    if not run['plan']['config'].get('extraBuyEnabled'):
        return False
    position = data['position']
    if number(position.get('size') or '0') != number(run['plan']['quantity']):
        return False
    if any(o['kind']=='CELL' and o['side']=='Buy' and o['status'] not in TERMINAL for o in orders):
        return False
    try:
        if (not entry_enabled(run) or run['stop_when_flat'] or run['short_pause_origin']!='NONE'
                or (run.get('cycle_tp_state') or {}).get('closing')):
            raise ValueError('New SELL orders are stopped by the current pause or cycle completion.')
        from .grid_operations import grid_operations
        if grid_operations(worker.database,str(run['user_id']),str(run['exchange_connection_id'])):
            raise ValueError('Another account operation must complete first.')
        admission = client.neutral_admission(run['symbol'])
        if (admission.get('openingAllowed') is not True or admission.get('marginMode')!='ISOLATED_MARGIN'
                or number(admission['leverage'])!=number(run['plan']['leverage'])):
            raise ValueError('Isolated, One-way or Leverage are not confirmed.')
        instrument = client.instrument_info(run['symbol'])['list'][0]
        fee = fee_facts(client,run['plan']['config'],run['trading_mode'])
        maker=max(number(fee['makerFeeRate']),number(run['plan']['makerFeeRate']))
        taker=max(number(fee['takerFeeRate']),number(run['plan']['takerFeeRate']))
        if not 0<=maker<1 or not 0<=taker<1:
            raise ValueError('Additional cell fees are not confirmed.')
        risk = risk_facts(client,run['symbol'],position,instrument,taker)
        available = spendable(worker.database,run['exchange_connection_id'],
            _free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),exclude_run=run['id'],ordinary=True,client=client)
        proposed = quote(run,orders,position,opened,instrument,client.orderbook(run['symbol'],limit=1),maker,taker,risk,available)
        key=hashlib.sha256(json.dumps({k:v for k,v in proposed.items() if k!='orderId'},sort_keys=True).encode()).hexdigest()
        if (run.get('short_reseed_state') or {}).get('lastAttemptKey') == key:
            return False
        fresh,signed=native_position(client,run['symbol'])
        fresh_opened=client.neutral_open_orders(run['symbol']).get('list')
        if (signed != number(data['signedQuantity']) or not stable(fresh,risk)
                or any(number(fresh[k])!=number(position[k]) for k in ['size','avgPrice','leverage'])
                or fresh_opened != opened):
            raise ValueError('The position or orders have changed; update the calculation of the additional cell.')
        if number(proposed['addition']) > 0:
            from .grid_neutral_auto_margin import _submit, _attempt, position_key
            last=_attempt(worker.database,run['id'])
            if (last and last['status']=='REJECTED' and last['facts'].get('source')=='SHORT_RESEED_MARGIN'
                    and last['facts'].get('positionKey')==position_key(position,orders)):
                raise ValueError('The exchange rejected margin allocation for the additional cell. Another top-up is blocked.')
            facts=dict(source='SHORT_RESEED_MARGIN',positionKey=position_key(position,orders),
                direction=1,liquidation=str(position['liqPrice']),
                collateralBefore=str(neutral_margin_collateral(run['exchange'],position)),
                revision=run['auto_margin_revision'],reseedQuote=proposed)
            with worker.database.connect() as db:
                db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run['exchange_connection_id']),))
                if grid_operations(worker.database,str(run['user_id']),str(run['exchange_connection_id'])):
                    raise ValueError('We are waiting for the account operation to complete.')
                attempt=db.execute("""INSERT INTO grid_auto_margin_transfers(neutral_run_id,symbol,status,amount_usdt,facts)
                    VALUES(%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                    (run['id'],run['symbol'],proposed['addition'],Jsonb(facts))).fetchone()
                if not attempt:return True
                journal(db,run['id'],'SHORT_RESEED_MARGIN_SEND',proposed)
            state(worker.database,run,'WAITING_MARGIN','Confirming margin for one cell within the budget. SELL has not been submitted.',quote=proposed)
            _submit(worker.database,client,run,attempt['id'],proposed['addition'],facts)
            return True
        source=next(o for o in orders if str(o['id'])==proposed['orderId'])
        proof={**proposed,'attemptKey':key,'originalPrice':str(source['price']),
               'originalResponse':str(source['response_price']) if source['response_price'] is not None else None}
        with worker.database.connect() as db:
            current=db.execute('SELECT * FROM neutral_grid_runs WHERE id=%s FOR UPDATE',(run['id'],)).fetchone()
            if (current['status']!='RUNNING' or not current['plan']['config'].get('extraBuyEnabled')
                    or current['short_pause_origin']!='NONE' or current['protection_revision']!=run['protection_revision']
                    or not entry_enabled(entry_account(db,run['exchange_connection_id']))):
                raise ValueError('The settings or permission to open a position changed.')
            claimed=db.execute("""UPDATE neutral_grid_orders SET status='SENT',price=%s,response_price=%s,time_in_force='FOK'
                WHERE id=%s AND status='WAITING' AND exchange_order_id IS NULL AND pending_price IS NULL RETURNING id""",
                (proposed['price'],proposed['response'],source['id'])).fetchone()
            if not claimed:return True
            journal(db,run['id'],'SHORT_RESEED_SEND',proof)
            db.execute('UPDATE neutral_grid_runs SET short_reseed_state=%s WHERE id=%s',
                (Jsonb(dict(status='VERIFYING',message='An additional SELL has been sent. TP saved; we confirm execution.',quote=proof)),run['id']))
        try:
            answer=client.place_order(symbol=run['symbol'],side='Sell',order_type='Limit',
                quantity=proposed['quantity'],price=proposed['price'],order_link_id=source['order_link_id'],
                time_in_force='FOK',reduce_only=False)
        except Exception as exc:
            rejected=getattr(exc,'rejected',False)
            with worker.database.connect() as db:
                db.execute('UPDATE neutral_grid_orders SET status=%s,proof=%s WHERE id=%s',
                    ('REJECTED' if rejected else 'UNCERTAIN',Jsonb(dict(error=str(exc))),source['id']))
                if rejected:restore_after_zero(db,run,source)
            if not rejected:state(worker.database,run,'VERIFYING','The response of the additional SELL is unknown; repetition is prohibited.',quote=proof)
        else:
            with worker.database.connect() as db:
                db.execute('UPDATE neutral_grid_orders SET exchange_order_id=%s WHERE id=%s',(answer.get('orderId'),source['id']))
        return True
    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
        state(worker.database,run,'WAITING',str(exc))
        return False
