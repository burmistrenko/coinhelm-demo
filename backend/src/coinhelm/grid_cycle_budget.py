"""Budget-limited opening window using shared LONG/SHORT native stress math.

No credit for an unfilled closing order, expected profit or a future margin
transfer. Deferred cells keep their identity and may enter only after fresh
confirmed collateral admission.
"""
from decimal import Decimal,ROUND_CEILING
from psycopg.types.json import Jsonb
from .grid_ledger import number
from .grid_margin_return import calculate,MINIMUM_TARGET
from .exchange.grid_margin import risk_facts,neutral_margin_collateral,addition_capacity


def window(position,instrument,risk,proposal,taker,budget,*,closing_check=None):
    """Largest whole-rung prefix that fits collateral PLUS opening reserves."""
    leverage=number(position['leverage'],'leverage');wallet=number(risk['collateral'],'collateral')
    multiplier=number(risk['marginMultiplier'],'native margin factor')
    risk_fee=max(taker,number(risk.get('marginCloseReserveRate','0'),'margin reserve'))
    native_wallet=neutral_margin_collateral(risk['exchange'],position)
    capacity=addition_capacity(risk['exchange'],position,instrument)
    best=None
    for count in range(len(proposal)+1):
        selected=proposal[:count]
        if count and closing_check:
            try:closing_check(selected)
            except ValueError as exc:
                if best is None:raise
                best['deferredReason']=str(exc)
                break
        rows=[dict(orderId=v['id'],side=position['side'],orderType='Limit',orderStatus='New',reduceOnly=False,price=v['target'],leavesQty=v['quantity']) for v in selected]
        result=calculate(position,instrument,risk,rows,taker,target_pct=MINIMUM_TARGET)
        deficit=max(Decimal(0),number(result['requiredCollateralUsdt'],'required')-wallet)
        addition=((deficit+(number(position['size'],'size')*number(instrument['priceFilter']['tickSize'],'tick') if deficit else 0))/multiplier).quantize(Decimal('.0001'),rounding=ROUND_CEILING)
        order_reserve=sum((number(v['target'],'price')*number(v['quantity'],'qty')*(1/leverage+2*risk_fee) for v in selected),Decimal(0))
        capital=native_wallet+addition+order_reserve
        if capital<=budget and (capacity is None or addition<=capacity):best=dict(count=count,selected=selected,addition=addition,capital=capital,orderReserve=order_reserve,analysis=result)
        else:break
    if best is None:raise ValueError('Even the current position does not fit into the Grid\'s budget and reserves.')
    return best


def cancel_openings_while_closing_waits(worker,client,run,orders):
    """Zero opening admission also retires already resting exposure, once."""
    from .grid_neutral import order_fact,journal
    opened=client.neutral_open_orders(run['symbol']).get('list')
    if not isinstance(opened,list):raise ValueError('The list of orders was not confirmed while waiting for closing cells.')
    for order in orders:
        if order['kind']!='CELL' or order['side']!='Sell' or order['status']!='OPEN':continue
        if order['cancel_sent']:return True
        fact=order_fact({**order,'symbol':run['symbol']},opened,run['plan'])
        if not fact or fact.get('orderStatus') not in {'New','PartiallyFilled'}:return True
        with worker.database.connect() as db:
            claimed=db.execute("""UPDATE neutral_grid_orders o SET cancel_sent=true,short_pause_cancel=true
                WHERE o.id=%s AND o.status='OPEN' AND NOT o.cancel_sent AND EXISTS (
                    SELECT 1 FROM neutral_grid_runs n WHERE n.id=o.run_id AND n.status='RUNNING'
                    AND n.cycle_risk_state->>'status'='WAITING_CLOSING' FOR SHARE) RETURNING o.id""",(order['id'],)).fetchone()
            if not claimed:return True
            journal(db,run['id'],'CLOSING_WAIT_CANCEL_OPENING',dict(orderId=str(order['id']),nativeId=str(fact['orderId'])))
        from .grid_neutral import cancel_for_reconciliation
        cancel_for_reconciliation(worker,client,run,order,fact['orderId'])
        return True
    return False


def _supervise(worker,client,run,orders,data):
    if not run.get('cycle_risk_budget_enabled') or run['status']!='RUNNING':return False
    from .grid_neutral import fee_facts,native_position,journal,entry_enabled
    from .grid_shift import plan
    from .grid_neutral_auto_margin import _attempt,_reconcile,_submit,position_key
    from .grid_neutral_portfolio import spendable
    from .multi_grid import _free_usdt
    if not entry_enabled(run):return True
    attempt=_attempt(worker.database,run['id'])
    if attempt and attempt['status'] in {'SUBMITTING','ACCEPTED','UNCERTAIN'}:
        if not _reconcile(worker.database,run,attempt,data['position'],orders):return True
    if any(o['pending_price'] is not None or (o['kind']=='CELL' and o['status'] in {'SENT','UNCERTAIN'}) for o in orders):return True
    p=data['position'];signed=number(data['signedQuantity'],'position')
    if not signed:
        from .grid_position_build import gradual
        if gradual(run['plan']):
            from .grid_placement_priority import nearest_first
            waiting=nearest_first([o for o in orders if o['kind']=='CELL' and o['side']=='Sell' and o['status']=='WAITING'],run['plan']['entryReference'])
            allowed=waiting[:1] if not any(o['kind']=='CELL' and o['status'] in {'OPEN','SENT','UNCERTAIN'} for o in orders) else []
            proof={'status':'READY','allowedIntervals':[o['interval_index'] for o in allowed],
                'targets':{str(o['interval_index']):str(o['price']) for o in allowed},'message':'First entry from flat; the next cell follows confirmation.'}
            with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET cycle_risk_state=%s WHERE id=%s',(Jsonb(proof),run['id']))
            run['cycle_risk_state']=proof
        return False
    side=p['side']
    if any(o['kind']=='CELL' and o['side']!=side and (o['status']=='WAITING' or (o['status']=='OPEN' and o['executed_quantity']>0)) for o in orders) or any(o['kind']=='CELL' and o['status']=='OPEN' and o['executed_quantity']>0 for o in orders):
        waiting={'status':'WAITING_CLOSING','allowedIntervals':[],'targets':{},'message':'First, we confirm closing cells and partial executions.'}
        with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET cycle_risk_state=%s WHERE id=%s',(Jsonb(waiting),run['id']))
        run['cycle_risk_state']=waiting
        from .trading_budget import POLICY
        partial=any(o['kind']=='CELL' and o['status']=='OPEN' and o['executed_quantity']>0 for o in orders)
        from .grid_placement_priority import nearest_first
        pending_closes=nearest_first(
            [o for o in orders if o['kind']=='CELL' and o['side']!=side and o['status']=='WAITING'],
            run['plan']['prices'][run['plan']['centerIndex']],
            closing_side='Buy' if side=='Sell' else 'Sell') if run['plan'].get('budgetAllocation')==POLICY else []
        if run['plan'].get('budgetAllocation')==POLICY and pending_closes and not partial:
            from .grid_neutral import send,NeutralFundsPending
            try:
                # The prior admitted prefix already covered resting openings.
                # Close first without cancelling valid committed SELLs merely
                # to reprice every accepted BUY. Unknown sends still reconcile.
                send(worker,client,run,pending_closes[0])
                return True
            except (NeutralFundsPending,ValueError,KeyError,ArithmeticError) as exc:
                waiting['message']=str(exc)
                with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET cycle_risk_state=%s WHERE id=%s',(Jsonb(waiting),run['id']))
        return cancel_openings_while_closing_waits(worker,client,run,orders)
    opening=[o for o in orders if o['kind']=='CELL' and o['side']==side and o['status'] not in {'FILLED','CANCELLED','REJECTED'}]
    instrument=client.instrument_info(run['symbol'])['list'][0]
    fee=fee_facts(client,run['plan']['config'],run['trading_mode']);taker=max(number(fee['takerFeeRate'],'taker'),number(run['plan']['takerFeeRate'],'taker'))
    risk=risk_facts(client,run['symbol'],p,instrument,taker)
    from .grid_balanced_budget import enabled as balanced
    if balanced(run['plan']):
        from .grid_balanced_budget import opening_layout
        proposal,_=opening_layout(run,p,orders,client.orderbook(run['symbol'],limit=1),instrument['priceFilter']['tickSize'])
    else:
        proposal,_=plan({'take_profit_price':run['plan']['takeProfitPrice'],'grid_shift_state':run.get('grid_shift_state'),'_shift_side':side},p,
            [dict(o,status='NEW',exchange_order_id=o['exchange_order_id'] or f"waiting:{o['id']}") for o in opening],
            [{'price':v} for v in run['plan']['prices']],client.orderbook(run['symbol'],limit=1),instrument['priceFilter']['tickSize'],entry_side=side)
    closing_check=None
    if run['plan'].get('gridType')=='SHORT':
        from .grid_short import validate_opening_closes
        closing=[o for o in orders if o['kind']=='CELL' and o['side']=='Buy' and o['status'] not in {'FILLED','CANCELLED','REJECTED'}]
        maker=max(number(fee['makerFeeRate'],'maker'),number(run['plan']['makerFeeRate'],'maker'))
        closing_check=lambda selected:validate_opening_closes(run['plan'],number(p['avgPrice'],'average'),
            abs(signed),closing,selected,maker,taker)
    if balanced(run['plan']):
        from .grid_balanced_budget import window as balanced_window
        from .grid_progressive_reserve import enabled as progressive,window as progressive_window
        if progressive(run['plan']):
            fitted=progressive_window(p,instrument,risk,proposal,taker,number(run['plan']['budget'],'budget'),
                closing_check=closing_check,resting=any(o['status']=='OPEN' for o in opening))
        else:
            fitted=balanced_window(p,instrument,risk,proposal,taker,number(run['plan']['budget'],'budget'),closing_check=closing_check)
    else:
        fitted=window(p,instrument,risk,proposal,taker,number(run['plan']['budget'],'budget'),closing_check=closing_check)
    chosen={v['id'] for v in fitted['selected']};by_id={str(o['id']):o for o in opening}
    allowed=sorted(by_id[v]['interval_index'] for v in chosen)
    proof=dict(deferredReason=fitted.get('deferredReason'),deferredCode=fitted.get('deferredCode'),status='ADMITTING',allowedIntervals=allowed,targets={str(by_id[v['id']]['interval_index']):v['target'] for v in fitted['selected']},capitalUsdt=str(fitted['capital']),orderReserveUsdt=str(fitted['orderReserve']),requiredMarginUsdt=str(fitted['addition']),deferredCount=len(opening)-len(chosen),targetPct=None if balanced(run['plan']) else str(MINIMUM_TARGET),edgePct='3' if balanced(run['plan']) else None)
    if balanced(run['plan']) and fitted.get('deferredCode')=='CLOSING_ROOM':
        proof['deferredDetail']=proof['deferredReason']
        proof['deferredReason']=f"The rest of the SELL orders are waiting for space for a response BUY before TP {run['plan']['takeProfitPrice']} USDT. After the levels are released, the grid will recalculate the available SELL orders."
    with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET cycle_risk_state=%s WHERE id=%s',(Jsonb(proof),run['id']))
    # Retire over-budget zero-fill openings before committing any new cash.
    for o in opening:
        if str(o['id']) in chosen or o['status']!='OPEN':continue
        if o['executed_quantity'] or o['cancel_sent']:return True
        with worker.database.connect() as db:
            claimed=db.execute("UPDATE neutral_grid_orders SET cancel_sent=true,short_pause_cancel=true WHERE id=%s AND status='OPEN' AND NOT cancel_sent RETURNING id",(o['id'],)).fetchone()
            if not claimed:return True
            journal(db,run['id'],'BUDGET_WINDOW_CANCEL',{'orderId':str(o['id']),'interval':o['interval_index']})
        client.cancel_order(run['symbol'],order_id=str(o['exchange_order_id']));return True
    amount=fitted['addition']
    if amount>0:
        available=spendable(worker.database,run['exchange_connection_id'],_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),exclude_run=run['id'],ordinary=True,client=client)
        if available is None or available<amount:raise RuntimeError('The Grid window is waiting for available funds within its budget.')
        fresh,fresh_qty=native_position(client,run['symbol'])
        if fresh_qty!=signed or number(fresh['avgPrice'],'average')!=number(p['avgPrice'],'average'):raise RuntimeError('The position changed before the budget was allocated.')
        capacity=addition_capacity(run['exchange'],fresh,instrument)
        if capacity is not None and amount>capacity:raise RuntimeError('The position value has changed; We recalculate the acceptable collateral.')
        key=position_key(fresh,orders)
        facts=dict(source='BUDGET_WINDOW',positionKey=key,liquidation=fresh['liqPrice'],direction=-1 if signed>0 else 1,collateralBefore=str(neutral_margin_collateral(run['exchange'],fresh)),revision=run['auto_margin_revision'],window=proof)
        # A rejected proof is never sent again for the same inventory/policy.
        if attempt and attempt['status']=='REJECTED' and attempt['facts'].get('source')=='BUDGET_WINDOW' and attempt['facts']['positionKey']==key and attempt['facts'].get('window',{}).get('allowedIntervals')==proof['allowedIntervals']:
            raise RuntimeError('The exchange rejected budget allocation. Verification is required; the request is not resubmitted.')
        with worker.database.connect() as db:
            db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run['exchange_connection_id']),))
            from .grid_operations import grid_operations
            if grid_operations(worker.database,str(run['user_id']),str(run['exchange_connection_id'])):return True
            from .grid_neutral import require_entry,entry_account
            require_entry(entry_account(db,run['exchange_connection_id']))
            available=spendable(worker.database,run['exchange_connection_id'],_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),exclude_run=run['id'],ordinary=True,client=client)
            if available is None or available<amount:raise RuntimeError('Available funds changed before the budget was allocated.')
            claim=db.execute("INSERT INTO grid_auto_margin_transfers(neutral_run_id,symbol,status,amount_usdt,facts) VALUES(%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id",(run['id'],run['symbol'],amount,Jsonb(facts))).fetchone()
        if claim:_submit(worker.database,client,run,claim['id'],str(amount),{})
        return True
    # Release only this verified prefix. No deferred intention is silently lost.
    with worker.database.connect() as db:
        db.execute('UPDATE neutral_grid_runs SET cycle_risk_state=%s WHERE id=%s',(Jsonb({**proof,'status':'READY'}),run['id']))
    run['cycle_risk_state']={**proof,'status':'READY'}
    return False


def supervise(worker,client,run,orders,data):
    try:return _supervise(worker,client,run,orders,data)
    except (ValueError,KeyError,ArithmeticError) as exc:
        # Missing native facts suspend new exposure, never reduce-only exits.
        blocked={'status':'BLOCKED','allowedIntervals':[],'targets':{},'message':str(exc)}
        with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET cycle_risk_state=%s WHERE id=%s',(Jsonb(blocked),run['id']))
        run['cycle_risk_state']=blocked
        return False
