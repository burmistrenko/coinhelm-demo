"""One owner-enabled average-anchored ladder, shared by both native adapters.

Only exact existing ordinary orders are amended. Native write persistence and
reconciliation reuse the same mechanism as pencil edits; no new exposure,
cancellation, margin transfer or retry of an unknown send is introduced.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from psycopg.types.json import Jsonb
from .grid_automation import allowed
from .exchange.bybit import BybitError
from .grid_ledger import number
from .grid_adaptive_ladder import step_size
from .grid_ladder_layout import saved_layout, rung_ranks, layout, next_amendment

ACTIVE = ('NEW','SUBMITTED','PARTIALLY_FILLED','WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED')


def unified(symbol):
    return isinstance(symbol.get('automation_controls'),dict) and 'shift' in symbol['automation_controls']


def state(database,symbol,status,message,**details):
    with database.connect() as c:
        side=symbol.get('_shift_side')
        value=dict(status=status,message=message,**details)
        if side:
            previous=c.execute('SELECT grid_shift_state FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                (symbol['run_id'],symbol['symbol'])).fetchone()['grid_shift_state'] or {}
            sides=dict(previous.get('sides') or {})
            sides[side]={**sides.get(side,{}),**value}
            statuses=[v['status'] for v in sides.values()]
            aggregate=next((v for v in ('VERIFYING','MOVING','READY','WAITING') if v in statuses),'ALIGNED')
            if len(sides)<2 and aggregate=='ALIGNED':aggregate='WAITING'
            value=dict(sides=sides,status=aggregate,message=' · '.join(
                f"{k.upper()}: {sides[k]['message']}" if k in sides else f'{k.upper()}: awaiting verification'
                for k in ('Buy','Sell')))
            if status in ('MOVING','VERIFYING'):value['lastMovedSide']=side
        c.execute("UPDATE grid_run_symbols SET grid_shift_state=COALESCE(grid_shift_state,'{}'::jsonb) || %s WHERE run_id=%s AND symbol=%s AND cycle_generation=%s",
            (Jsonb(value),symbol['run_id'],symbol['symbol'],symbol['cycle_generation']))


def ladder_step(levels,tick):
    """Saved initial step rounded down to the exchange tick (shared by auto-shift and the ladder repair)."""
    tick=number(tick,'tick')
    if tick<=0:raise ValueError('No positive exchange tick size is available.')
    step=(step_size(levels)/tick).to_integral_value(rounding=ROUND_DOWN)*tick
    if step<=0:raise ValueError('The initial Grid step is less than the exchange tick.')
    return step


def plan(symbol,position,orders,levels,book,tick,*,entry_side='Buy'):
    """Both sides use the current position average and the saved initial step.

    Center is an occupied position, not an additional order. Each half-ladder
    has adjacent levels one original step apart. Native ticks never widen it.
    """
    tick=number(tick,'tick')
    step=ladder_step(levels,tick)
    if position.get('side')!=entry_side or str(position.get('positionIdx'))!='0' or number(position['size'],'size')<=0:
        raise ValueError(f'There is no confirmed {"LONG" if entry_side == "Buy" else "SHORT"} position.')
    avg=number(position['avgPrice'],'average');bid=number(book['b'][0][0],'bid');ask=number(book['a'][0][0],'ask')
    if not 0<bid<ask or avg<=0:raise ValueError('No confirmed average entry price or order book is available.')
    saved=saved_layout(symbol.get('grid_shift_state'),symbol.get('_shift_side'))
    result=[]
    for side in ('Buy','Sell'):
        selected=[o for o in orders if o['side']==side]
        ranks=rung_ranks(selected,saved,physical=symbol.get('_physical_rungs',False))
        for o in sorted(selected,key=lambda o:(ranks[str(o['id'])][0],str(o['id']))):
            if o['status'] not in ('NEW','SUBMITTED') or not o.get('exchange_order_id') or number(o.get('executed_quantity') or 0,'fill')!=0:
                raise ValueError('The cell is executing or awaiting reconciliation; leveling is delayed.')
            rank,rung_key=ranks[str(o['id'])]
            anchor=(avg/tick).to_integral_value(rounding=ROUND_DOWN if side=='Buy' else ROUND_UP)*tick
            target=anchor+(-step*rank if side=='Buy' else step*rank)
            if side == 'Buy' and entry_side == 'Sell' and symbol.get('_closing_price_cap') is not None:
                # This cap already proves both passive execution and minimum
                # NET for the complete SHORT closing side. Keep full steps.
                nearest=min(anchor-step,number(symbol['_closing_price_cap'],'closing cap'))
                target=nearest-step*(rank-1)
            tp = number(symbol['take_profit_price'],'TP')
            if target <= 0 or (target >= tp if entry_side == 'Buy' else target <= tp):
                boundary = 'below' if entry_side == 'Buy' else 'higher'
                raise ValueError(f'The entire ladder with the initial step does not fit {boundary} of the final TP.')
            if (side=='Buy' and target>=ask) or (side=='Sell' and target<=bid):
                raise ValueError('The ladder from the average price crosses the market; We are waiting for the price at which orders will remain PostOnly.')
            result.append(dict(id=str(o['id']),nativeId=str(o['exchange_order_id']),side=side,
                rank=rank,rungKey=rung_key,before=str(o['price']),target=str(target),quantity=str(o['quantity']),
                response=str(target+step if side=='Buy' else target-step)))
    return result,step


def supervise(worker,client,symbol,position):
    from . import grid_order_price as edits
    if not unified(symbol):return
    if not allowed(symbol,'shift'):
        state(worker.database,symbol,'OFF','Auto shift is disabled. Manual price editors are available.')
        return
    sides=('Buy','Sell') if (symbol.get('grid_shift_state') or {}).get('lastMovedSide')=='Sell' else ('Sell','Buy')
    for side in sides:
        if _supervise_side(worker,client,dict(symbol,_shift_side=side),position):
            break  # Preserve one native amendment per monitoring pass.


def _supervise_side(worker,client,symbol,position):
    from . import grid_order_price as edits
    try:
        if symbol['status']!='RUNNING':
            raise ValueError('Grid is on pause.')
        if symbol['_shift_side']=='Buy' and worker._buy_is_paused(symbol):
            raise ValueError('BUY on pause; SELL is independently verified.')
        from .grid_buy_trailing import reserves_pending
        from .grid_sell_reseed import pending_account
        if reserves_pending(worker.database,symbol) or pending_account(worker.database,symbol):
            raise ValueError('First, we check the previously started operation.')
        with worker.database.connect() as c:
            orders=c.execute("""SELECT o.* FROM grid_orders o WHERE run_id=%s AND symbol=%s AND cycle_number=%s
                AND role IN ('CELL_BUY','CELL_SELL') AND status=ANY(%s)
                AND NOT EXISTS (SELECT 1 FROM grid_lifebuoys l WHERE l.batch_id=o.extra_buy_batch_id)""",
                (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],list(ACTIVE))).fetchall()
            levels=c.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s',
                (symbol['run_id'],symbol['symbol'])).fetchall()
        orders=[o for o in orders if o['side']==symbol['_shift_side']]
        deferred=[o for o in orders if o['status']=='WAITING_POST_ONLY'
                  and not o.get('exchange_order_id') and number(o.get('executed_quantity') or 0,'fill')==0]
        if deferred:
            observed=client.open_orders_for_symbol(symbol['symbol'])['list']
            if any(n.get('orderLinkId')==o['order_link_id'] for o in deferred for n in observed):
                raise ValueError('A waiting cell is found on the exchange; reconciliation is required first.')
            orders=[o for o in orders if o not in deferred]
        if not orders:
            state(worker.database,symbol,'ALIGNED','There are no active cells to shift.');return
        instrument=next(i for i in client.instrument_info(symbol['symbol'])['list'] if i['symbol']==symbol['symbol'])
        book=client.orderbook(symbol['symbol'],limit=1)
        proposal,step=plan(symbol,position,orders,levels,book,instrument['priceFilter']['tickSize'])
        changed=[v for v in proposal if Decimal(v['before'])!=Decimal(v['target'])]
        if not changed:
            state(worker.database,symbol,'ALIGNED','The side cells are aligned from the average price of the position with the original step.',anchor=str(position['avgPrice']),step=str(step));return
        # Whole-plan admission before the first amend. Future passes recompute
        # from native current inventory; no stale plan survives a fill.
        from .grid_flexible_cash import available_usdt
        from .grid_margin_return import snapshot,calculate
        from .grid_budget_rebalance import rebalance_budget_margin,fingerprint
        from .grid_buy_trailing import fit_capital
        rates=next(r for r in client.fee_rate(symbol['symbol'])['list'] if r['symbol']==symbol['symbol'])
        checked=dict(symbol,maker_fee_rate=max(number(symbol['maker_fee_rate'],'maker'),number(rates['makerFeeRate'],'maker')),
            taker_fee_rate=max(number(symbol['taker_fee_rate'],'taker'),number(rates['takerFeeRate'],'taker')),
            _automatic_shift=True,adaptive_ladder_enabled=False)
        native=client.open_orders_for_symbol(symbol['symbol'])['list']
        byid={str(o['orderId']):o for o in native}
        for o in orders:
            fact=byid.get(str(o['exchange_order_id']))
            if not fact or fact.get('orderLinkId')!=o['order_link_id'] or fact.get('side')!=o['side'] or number(fact['price'],'price')!=number(o['price'],'price') or number(fact.get('cumExecQty'),'fill')!=0 or number(fact['qty'],'qty')!=number(o['quantity'],'qty'):
                raise ValueError('Cell prices or executions have changed; We are waiting for the exchange reconciliation.')
        # Validate every SELL's source fees/NET without using old peer prices as
        # a floor; the complete proposed ladder itself supplies spacing.
        for item in proposal:
            if item['side']!='Sell':continue
            o=next(o for o in orders if str(o['id'])==item['id'])
            pricing=dict(checked,quantity_per_cell=o['quantity'])
            if o.get('cell_min_net_usdt') is not None:pricing['min_net_profit_usdt']=o['cell_min_net_usdt']
            floor,ok=worker._live_safe_sell_target(client,pricing,Decimal(item['target']),
                paired_order_id=o.get('paired_order_id'),level_index=o['level_index'],tick_size=instrument['priceFilter']['tickSize'],
                **({'source_fill_quantity':o['source_fill_quantity']} if o.get('source_fill_quantity') is not None else {}))
            if not ok or floor>Decimal(item['target']):raise ValueError(f'SELL {item["target"]} does not cover fees and minimum profits; safe price from {floor}.')
        buys=[v for v in proposal if v['side']=='Buy']
        if buys:
            risk=snapshot(worker.database,client,checked,target_pct='3')
            fresh=next(p for p in client.position(symbol['symbol'])['list'] if p['symbol']==symbol['symbol'])
            if fingerprint(fresh)!=fingerprint(position):raise ValueError('The position changed; recalculating the order ladder.')
            targets={v['nativeId']:v['target'] for v in buys}
            projected=calculate(fresh,instrument,risk['risk'],[dict(o,price=targets.get(str(o['orderId']),o['price'])) for o in native],checked['taker_fee_rate'],target_pct='3')
            if Decimal(projected['distanceWithCurrentCollateralPct'])<3:
                raise ValueError('After all BUY fills, the full BUY ladder would not maintain 3% distance to liquidation; a manual margin top-up is required.')
            with worker.database.connect() as c:
                initial=c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                    (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone()
            cash=rebalance_budget_margin(worker.database,client,checked,initial,position=fresh,dry_run=True) if initial else None
            fitted=fit_capital(buys,checked,fresh,cash,instrument['priceFilter']['tickSize']) if isinstance(cash,dict) else None
            if not fitted or available_usdt(client)<fitted[3]+max(Decimal(0),fitted[2]-Decimal(cash['fee_reserve'])):raise ValueError('Grid\'s funds and reserves are not enough for the entire ladder; orders have been saved.')
        state(worker.database,symbol,'READY','The ladder has been checked; We transfer existing orders.',layout=layout(proposal,position['avgPrice']))
        item=next_amendment(proposal,orders,step)
        if item is None:
            state(worker.database,symbol,'WAITING','The stage waits for the neighboring request to be released.');return False
        checked['_shift_response_price']=item['response']
        q=edits.quote(worker,client,checked,item['nativeId'],item['target'])
        if q.get('status')!='QUOTED':raise ValueError(q.get('message') or 'The transfer requires confirmed margin.')
        with worker.database.connect() as c:
            row=c.execute('SELECT * FROM grid_order_price_edits WHERE id=%s',(q['editId'],)).fetchone()
        result=edits.apply(worker,client,checked,row)
        state(worker.database,symbol,'MOVING' if result['status']=='DONE' else 'VERIFYING',
            f'Shift {item["side"].upper()}: {item["before"]} → {item["target"]}. '+result['message'],anchor=str(position['avgPrice']),step=str(step))
        return True
    except (BybitError,ValueError,KeyError,TypeError,ArithmeticError,StopIteration) as exc:
        state(worker.database,symbol,'WAITING',f'Shift expected: {exc}')
