"""Price-only amendments for confirmed SHORT cells."""

from decimal import Decimal

from psycopg.types.json import Jsonb

from . import grid_shift
from .exchange.grid_margin import risk_facts
from .grid_margin_return import MINIMUM_TARGET, calculate
from .grid_neutral_portfolio import spendable
from .grid_short import closing_ceiling, closing_buy_layout, short_exit_prices, take_profit_reference
from .multi_grid import _free_usdt


def apply_shift(worker, client, run, orders, position, opened):
    from .grid_neutral import fee_facts, number, order_fact

    plan = run['plan']
    from .grid_directional_strategy import paired
    if paired(plan):
        return
    if any(o['pending_price'] is not None for o in orders):
        return
    resting = [o for o in orders if o['kind'] == 'CELL' and o['status'] == 'OPEN']
    if not resting and not any(o['kind']=='CELL' and o['side']=='Buy' and o['status']=='WAITING' for o in orders):
        return
    config = plan['config']
    instrument = client.instrument_info(run['symbol'])['list'][0]
    fee = fee_facts(client, config, run['trading_mode'])
    maker = max(number(fee['makerFeeRate']), number(plan['makerFeeRate']))
    taker = max(number(fee['takerFeeRate']), number(plan['takerFeeRate']))
    if not 0 <= maker < 1 or not 0 <= taker < 1:
        raise ValueError('The fee rate for the shift has not been confirmed.')
    tick = number(instrument['priceFilter']['tickSize'])
    tp, _ = short_exit_prices(number(plan['entryReference']), tick, run['take_profit_pct'], run['stop_loss_pct'],
        automatic_tp=number(plan['automaticTakeProfitPrice']) if plan.get('automaticTakeProfitPrice') is not None else None,tp_reference=take_profit_reference(plan))
    book = client.orderbook(run['symbol'], limit=1)
    levels = [{'price': value} for value in plan['prices']]
    avg = number(position['avgPrice'])
    minimum = number(config.get('minNetProfitUsdt') or 0)
    enabled=bool(config.get('shiftEnabled'))
    for side in ('Buy', 'Sell'):
        if side == 'Sell' and (run['short_pause_origin'] != 'NONE' or (run.get('cycle_risk_budget_enabled') and (run.get('cycle_risk_state') or {}).get('status')!='READY')):
            continue
        selected = [o for o in resting if o['side'] == side]
        if side=='Buy' and enabled:
            selected=[o for o in orders if o['kind']=='CELL' and o['side']=='Buy' and o['status'] not in {'FILLED','CANCELLED','REJECTED'}]
        if side=='Sell' and run.get('cycle_risk_budget_enabled'):
            allowed=(run.get('cycle_risk_state') or {}).get('allowedIntervals',[])
            selected=[o for o in orders if o['kind']=='CELL' and o['side']==side and o['status'] in {'OPEN','WAITING'} and o['interval_index'] in allowed]
        if not selected:
            continue
        guard=not enabled and side=='Buy' and any(
            number(o['price'])>closing_ceiling(avg,number(o['quantity']),minimum,maker,taker,tick) for o in selected)
        if not enabled and not guard:
            continue
        try:
            if any(o['status']!='WAITING' and not order_fact({**o, 'symbol': run['symbol']}, opened, plan) for o in selected):
                raise ValueError('Accurate valid SHORT orders required.')
            if side=='Buy':
                proposal,step=closing_buy_layout(run,position,selected,book,tick,maker,taker)
            else:
                from .grid_balanced_budget import enabled as balanced,opening_layout
                if balanced(plan):
                    proposal,step=opening_layout(run,position,selected,book,tick,reanchor=True)
                else:
                    proposal, step = grid_shift.plan({'take_profit_price': tp, 'grid_shift_state': run.get('grid_shift_state'), '_shift_side': side}, position,
                                              [{**o, 'status': 'NEW','exchange_order_id':o['exchange_order_id'] or f"waiting:{o['id']}"} for o in selected], levels, book, tick,
                                              entry_side='Sell')
            by_id = {str(order['id']): order for order in selected}
            changes = [item for item in proposal if by_id[item['id']]['status']=='OPEN' and number(item['before']) != number(item['target'])
                       and by_id[item['id']]['rejected_price'] != number(item['target'])]
            min_notional = number(instrument['lotSizeFilter']['minNotionalValue'])
            for item in proposal:
                price, qty, response = map(number, (item['target'], item['quantity'], item['response']))
                if price * qty < min_notional or response <= tp:
                    raise ValueError('The shift exceeds the price or volume limits.')
                opening, closing = (avg, price) if side == 'Buy' else (price, response)
                if qty * (opening * (1 - taker) - closing * (1 + maker)) < minimum:
                    raise ValueError('The shift does not cover fees and the NET minimum.')
            if side == 'Sell':
                require_opening_risk(worker, client, run, orders, position, opened, instrument, proposal, taker)
        except (ValueError, ArithmeticError, KeyError) as exc:
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_runs SET snapshot=snapshot || %s WHERE id=%s",
                           (Jsonb({f'shift{side}': str(exc)}), run['id']))
            continue

        # Persist the complete shared layout before the first native write.
        # Snapshot replacement and process restart must not erase rung identity.
        from .grid_ladder_layout import layout
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_runs SET grid_shift_state=jsonb_set(COALESCE(grid_shift_state,'{}'::jsonb),ARRAY['sides'],COALESCE(grid_shift_state->'sides','{}'::jsonb) || %s) WHERE id=%s",
                       (Jsonb({side:{'layout':layout(proposal,avg,physical=side=='Buy')}}),run['id']))
            db.execute("UPDATE neutral_grid_runs SET snapshot=snapshot - %s WHERE id=%s",(f'shift{side}',run['id']))
        if not changes:continue
        from .grid_ladder_layout import next_amendment
        change=next_amendment(proposal,selected,step)
        if change is None:return
        return amend(worker, client, run, position, opened, change,guard=guard)


def amend(worker, client, run, position, opened, change, *, guard=False, fee_guard=False):
    from .grid_neutral import journal, native_position, number

    fresh, qty = native_position(client, run['symbol'])
    if qty != (number(position['size']) if position.get('side')=='Buy' else -number(position['size'])) or number(fresh['avgPrice']) != number(position['avgPrice']):
        raise RuntimeError('The SHORT position changed during the offset calculation.')
    refreshed = client.neutral_open_orders(run['symbol']).get('list')
    if not isinstance(refreshed, list) or refreshed != opened:
        raise RuntimeError('SHORT orders changed during offset calculation.')
    with worker.database.connect() as db:
        claimed = db.execute("""UPDATE neutral_grid_orders o SET pending_price=%s,pending_response_price=%s,updated_at=now()
                WHERE o.id=%s AND o.status='OPEN' AND o.executed_quantity=0 AND o.pending_price IS NULL
                AND EXISTS (SELECT 1 FROM neutral_grid_runs n JOIN exchange_connections a ON a.id=n.exchange_connection_id
                    WHERE n.id=o.run_id AND n.status='RUNNING' AND (%s OR n.plan->'config'->>'shiftEnabled'='true')
                    AND (o.side='Buy' OR n.short_pause_origin='NONE' OR %s)
                    AND (a.trading_mode='DEMO' OR (a.trading_mode='LIVE' AND a.live_trading_enabled
                         AND a.verification_status='ok')) FOR SHARE OF n) RETURNING id""",
                (change['target'], change['response'], change['id'], guard or fee_guard, fee_guard)).fetchone()
        if not claimed:
            return
        journal(db, run['id'], 'PAIR_SOURCE_STEP_SEND' if change.get('pairClosePolicy') == 'ACTUAL_SOURCE_STEP_V1' else 'PAIR_FEE_GUARD_SEND' if fee_guard else 'AVERAGE_BUY_SEND' if guard else 'SHIFT_SEND', change)
    try:
        client.amend_order(run['symbol'], order_id=change['nativeId'], price=change['target'])
    except Exception as exc:
        not_sent = getattr(exc, 'not_sent', False)
        rejected = getattr(exc, 'rejected', False)
        with worker.database.connect() as db:
            if rejected or not_sent:
                db.execute('''UPDATE neutral_grid_orders SET rejected_price=pending_price,pending_price=NULL,
                        pending_response_price=NULL WHERE id=%s''' if not not_sent else
                        '''UPDATE neutral_grid_orders SET pending_price=NULL,pending_response_price=NULL WHERE id=%s''',
                        (change['id'],))
            journal(db, run['id'], 'SHIFT_NOT_SENT' if not_sent else 'SHIFT_REJECTED' if rejected else 'SHIFT_UNCERTAIN',
                    {**change, 'error': str(exc)})
        raise RuntimeError(f'SHORT price shift requires reconciliation: {exc}') from exc
    return True


def require_opening_risk(worker, client, run, orders, position, opened, instrument, proposal, taker):
    from .grid_neutral import TERMINAL

    allowed=(run.get('cycle_risk_state') or {}).get('allowedIntervals',[])
    if any(o['kind'] == 'CELL' and o['side'] == 'Sell' and o['status'] not in TERMINAL | {'OPEN'}
           and (not run.get('cycle_risk_budget_enabled') or (o['interval_index'] in allowed and o['status']!='WAITING')) for o in orders):
        raise ValueError('First confirm all opening SELL orders.')
    risk = risk_facts(client, run['symbol'], position, instrument, taker)
    from .grid_balanced_budget import enabled as balanced,window as balanced_window
    if balanced(run['plan']):
        from .grid_short import validate_opening_closes
        closing=[o for o in orders if o['kind']=='CELL' and o['side']=='Buy' and o['status'] not in TERMINAL]
        fitted=balanced_window(position,instrument,risk,proposal,taker,Decimal(run['plan']['budget']),
            closing_check=lambda selected:validate_opening_closes(run['plan'],Decimal(position['avgPrice']),
                Decimal(position['size']),closing,selected,Decimal(run['plan']['makerFeeRate']),taker))
        if fitted['count']!=len(proposal):raise ValueError(fitted.get('deferredReason') or 'Moving SELL is out of budget.')
        return
    targets = {item['nativeId']: item['target'] for item in proposal}
    revised = [{**row, 'price': targets.get(str(row['orderId']), row['price'])} for row in opened]
    if run.get('cycle_risk_budget_enabled'):
        desired={item['id']:item for item in proposal}
        revised.extend(dict(orderId=f"waiting:{o['id']}",side='Sell',orderType='Limit',orderStatus='New',reduceOnly=False,price=desired[str(o['id'])]['target'],leavesQty=str(o['quantity']-o['executed_quantity'])) for o in orders if o['status']=='WAITING' and str(o['id']) in desired)
    result = calculate(position, instrument, risk, revised, taker, target_pct=MINIMUM_TARGET)
    delta = sum((max(Decimal(0), Decimal(item['target']) - Decimal(item['before'])) * Decimal(item['quantity'])
                 for item in proposal), Decimal(0))
    available = spendable(worker.database, run['exchange_connection_id'],
                          _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'), exclude_run=run['id'], ordinary=True,client=client)
    required = delta * (1 / Decimal(run['plan']['leverage']) + 2 * taker)
    if (Decimal(result['distanceWithCurrentCollateralPct']) < MINIMUM_TARGET
            or Decimal(result['reserveUsdt']) > Decimal(run['plan']['budget'])
            or available is None or available < required):
        raise ValueError('The SELL shift awaits confirmed liquidation buffer and available funds.')
