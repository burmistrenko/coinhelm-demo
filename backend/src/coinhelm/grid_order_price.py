"""User-selected native limit amendments; exact identity and no write replay."""
import uuid
from dataclasses import dataclass
from decimal import Decimal
from psycopg.types.json import Jsonb
from .grid_extra_buy import num
from .grid_lifebuoy import portfolio, executions
from .grid_ledger import Scope, number as signed_number

PENDING=('SUBMITTING','ACCEPTED','UNCERTAIN')
DEMO_FEE_CONTEXT='VERIFIED_BYBIT_DEMO_MANUAL_ORDER_PRICE'


@dataclass(frozen=True)
class ManualDemoFee:
    """server-verified Bybit Demo fee context for ONE explicit manual price quote/apply.

    Built only by `manual_demo_fee`, which grid_order_price_api.handle calls after its owned-run
    check. Request payloads, saved quote JSON, symbol flags and client base URLs never create one.
    Without it (Live, Binance, unbound, automatic shift, ladder repair, any direct caller) preflight
    keeps the exact legacy native fee_rate read.
    """
    account_id: str
    run_id: str
    exchange: str='BYBIT'
    trading_mode: str='DEMO'


def manual_demo_fee(database, client, symbol):
    """Reuse the existing verification; None (no query) for Live, Binance and unbound clients."""
    from .grid_extra_buy import verified_bybit_demo_fee_account
    account=verified_bybit_demo_fee_account(database,client,symbol)
    if account is None:return None
    return ManualDemoFee(account_id=str(account['id']),run_id=str(symbol['run_id']))


def _demo_fee_account(demo_fee, client, symbol):
    """No I/O. Any contradiction between the context, bound client store and symbol refuses."""
    from .grid_extra_buy import FEE_UNCONFIRMED
    store=getattr(client,'_coinhelm_fee_store',None)
    if (not isinstance(demo_fee,ManualDemoFee) or demo_fee.exchange!='BYBIT' or demo_fee.trading_mode!='DEMO'
            or symbol.get('_automatic_shift') or symbol.get('_ladder_repair')
            or getattr(client,'exchange',None)!='BYBIT' or str(symbol.get('run_id'))!=demo_fee.run_id
            or not isinstance(store,tuple) or len(store)!=4 or str(store[1])!=demo_fee.account_id
            or store[2]!='BYBIT' or store[3]!='DEMO'):
        raise ValueError(FEE_UNCONFIRMED)
    return dict(id=demo_fee.account_id,exchange='BYBIT',trading_mode='DEMO')


class MarginRequired(ValueError):
    def __init__(self, proof):
        self.proof=proof
        super().__init__(f"After all BUY fills, the distance to liquidation is {Decimal(proof['distanceAfterBuysPct']):.3f}%, below the required {proof['targetPct']}%. Calculate a margin top-up.")


def view(row):
    return dict(editId=str(row['id']),status=row['status'],symbol=row['symbol'],side=row['side'],
        oldPrice=str(row['old_price']),newPrice=str(row['new_price']),quantity=str(row['quantity']),
        message=row['message'],**row['proof'])


def target(db,symbol,native_id):
    with db.connect() as c:
        orders=c.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s
          AND cycle_number=%s AND exchange_order_id=%s AND role IN ('CELL_BUY','CELL_SELL')""",
          (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],native_id)).fetchall()
        pairs=c.execute("""SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s
          AND cycle_generation=%s AND sell_order_id=%s""",
          (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'],native_id)).fetchall()
        if len(orders)+len(pairs)!=1:raise ValueError('A unique cell order could not be found on the selected account. Change TP through position management.')
        pair=pairs[0] if pairs else None
        order=orders[0] if orders else None
        if order and order.get('extra_buy_batch_id'):
            owners=c.execute('SELECT * FROM grid_lifebuoys WHERE batch_id=%s',(order['extra_buy_batch_id'],)).fetchall()
            if len(owners)>1:raise ValueError('Ambiguous affiliation of BUY to the rescue pair.')
            pair=owners[0] if owners else None
        if pair and (pair['status'] not in {'BUY_PENDING','SELL_OPEN'} or pair.get('cancel_requested') or pair.get('stop_requested')):
            raise ValueError('The pair is filling, being canceled or awaiting reconciliation.')
    return order,pair


def native_fact(client,symbol,identity,link,side,quantity):
    # Prefer a current open snapshot; history is needed for late terminal facts.
    rows=client.open_orders_for_symbol(symbol).get('list')
    if not isinstance(rows,list):raise ValueError('There is no confirmed list of exchange orders.')
    exact=[r for r in rows if str(r.get('orderId'))==str(identity)]
    if not exact:
        exact=[r for r in client.order_history(symbol,order_link_id=link).get('list',[])
               if str(r.get('orderId'))==str(identity)]
    if len(exact)!=1:raise ValueError('The exchange has not confirmed the exact order; Repetition of changes is prohibited.')
    fact=exact[0]
    if (fact.get('symbol')!=symbol or fact.get('orderLinkId')!=link or fact.get('side')!=side
        or num(fact.get('qty'))!=num(quantity) or not 0<=num(fact.get('cumExecQty'))<=num(quantity)
        or fact.get('orderType')!='Limit'
        or fact.get('reduceOnly') is not (side=='Sell') or fact.get('timeInForce') not in {'GTX','PostOnly'}):
        raise ValueError('The order side, quantity, ID or PostOnly setting does not match.')
    return fact


def preflight(worker,client,symbol,native_id,price,*,demo_fee=None):
    # Verified Bybit Demo manual context only; refused before any read when contradicted.
    demo_account=None if demo_fee is None else _demo_fee_account(demo_fee,client,symbol)
    from .grid_flexible_cash import available_usdt,margin_mode
    from .grid_margin_return import snapshot,calculate
    from .grid_budget_rebalance import rebalance_budget_margin
    from .grid_buy_trailing import fit_capital,reserves_pending
    from .grid_buy_reentry import pending as reentry_pending
    from .multi_grid import _close_floor
    from .grid_automation import allowed
    from .grid_shift import unified
    if symbol.get('_automatic_shift') and (symbol['status']!='RUNNING' or not unified(symbol) or not allowed(symbol,'shift')):
        raise ValueError('Autoshift is disabled.')
    db=worker.database
    try:price=num(price)
    except (ArithmeticError,TypeError,ValueError) as exc:raise ValueError('Enter a positive ending price.') from exc
    if symbol['status'] not in {'RUNNING','POSITION_ONLY'} or price<=0:raise ValueError('There is no working cell or the price is not positive.')
    # The ladder repair owns the waiting (lost) reply BUYs itself, so they do not block its own moves.
    if reserves_pending(db,symbol) or (reentry_pending(db,symbol) and not symbol.get('_ladder_repair')):raise ValueError('First, wait for confirmation of the BUY transfer.')
    if margin_mode(client,symbol['symbol'])!='ISOLATED_MARGIN':raise ValueError('An isolated margin is required.')
    order,pair=target(db,symbol,str(native_id))
    if (symbol['status']=='RUNNING' and not pair and unified(symbol)
        and allowed(symbol,'shift') and not symbol.get('_automatic_shift') and not symbol.get('_ladder_repair')):
        raise ValueError('Turn off autoshift before manually changing the cell price.')
    side=order['side'] if order else 'Sell'
    from .grid_pair_step import enabled as source_step_enabled
    if side == 'Sell' and order and not pair and source_step_enabled(symbol):
        raise ValueError('The source-pair cell target is fixed at one step from its actual opening price. Manual closing-price adjustment is unavailable.')
    quantity=order['quantity'] if order else pair['sell_quantity']
    old=num(order['price'] if order else pair['sell_price'])
    link=order['order_link_id'] if order else pair['sell_link_id']
    fact=native_fact(client,symbol['symbol'],native_id,link,side,quantity)
    if fact['orderStatus']!='New' or num(fact['cumExecQty'])!=0:
        raise ValueError('The order is already being executed or completed. Wait for the reconciliation of executions; its volume does not change.')
    if num(fact['price'])!=old:raise ValueError('The order price has already changed on the exchange. Update the list.')
    if price==old:raise ValueError('Enter a different price.')
    instrument=next(i for i in client.instrument_info(symbol['symbol'])['list'] if i['symbol']==symbol['symbol'])
    filters=instrument['priceFilter'];tick=num(filters['tickSize'])
    if tick<=0 or price%tick:raise ValueError(f'The price must align with the exchange tick size of {tick}.')
    for key,invalid in [('minPrice',lambda v:price<v),('maxPrice',lambda v:price>v)]:
        if filters.get(key) and num(filters[key])>0 and invalid(num(filters[key])):raise ValueError('The price is outside the exchange filters.')
    lot=instrument.get('lotSizeFilter') or {}
    if lot.get('minNotionalValue') and price*num(quantity)<num(lot['minNotionalValue']):raise ValueError('The order notional is below the exchange minimum.')
    book=client.orderbook(symbol['symbol'],limit=1);bid,ask=num(book['b'][0][0]),num(book['a'][0][0])
    if not 0<bid<ask or (side=='Buy' and price>=ask) or (side=='Sell' and price<=bid):
        raise ValueError('The price crosses the market. Select a price for your pending PostOnly order.')
    if price>=num(symbol['take_profit_price']):raise ValueError('The cell price must be below the total TP.')
    fee_proof=None
    if demo_account is None:
        rates=[r for r in client.fee_rate(symbol['symbol'])['list'] if r['symbol']==symbol['symbol']]
        if len(rates)!=1:raise ValueError('Exchange fees have not been confirmed.')
        maker=max(num(symbol['maker_fee_rate']),num(rates[0]['makerFeeRate']))
        taker=max(num(symbol['taker_fee_rate']),num(rates[0]['takerFeeRate']))
    else:
        # Existing Demo policy and per-role max(evidenced,saved plan); rate limits propagate.
        from .grid_extra_buy import demo_fee_facts
        maker,taker,fee_proof=demo_fee_facts(db,client,symbol,demo_account,context=DEMO_FEE_CONTEXT)
    checked=dict(symbol,maker_fee_rate=maker,taker_fee_rate=taker)
    with db.connect() as c:
        run=c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        buy=None
        if pair:
            buys=c.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=%s',(pair['batch_id'],)).fetchall()
            if len(buys)!=1:raise ValueError('Purchase of the pair has not been confirmed.')
            buy=buys[0]
    proof=dict(nativeOrderId=str(native_id),orderLinkId=link,tick=str(tick),maker=str(maker),taker=str(taker))
    if fee_proof is not None:
        proof['feeEvidence']=fee_proof  # verified Bybit Demo only; legacy proofs stay key-for-key unchanged
    if symbol.get('_ladder_repair'):
        # Repair of the whole ladder after a missed cell; independent of the auto-shift setting.
        if pair:raise ValueError('A rescue pair is not part of the ladder repair.')
        proof.update(ladderRepair=True)
    elif symbol.get('_automatic_shift'):
        if pair:raise ValueError('The rescue pair does not enter the automatic ladder.')
        proof.update(automaticShift=True,responsePrice=str(symbol['_shift_response_price']))
    target_pct=Decimal('3')
    if pair:
        peers=portfolio(db,client,symbol,admission=True) if side=='Buy' else []
        config=pair['config']
        if side=='Sell':
            bf=native_fact(client,symbol['symbol'],buy['exchange_order_id'],buy['order_link_id'],'Buy',buy['quantity'])
            if bf['orderStatus']!='Filled':raise ValueError('Wait until the purchase of the pair is completed.')
            scope=Scope(client.exchange,str(run['exchange_connection_id']),str(symbol['run_id']),symbol['symbol'],symbol['cycle_number'])
            fills=executions(client,scope,bf,'BUY',num(buy['quantity']))
            from .grid_ledger import source_sell_floor, _fees_usdt
            from .grid_lifebuoy import marks
            fee_marks=marks(client,fills)
            floor=source_sell_floor(scope,fills[0].order_id,fills,source_quantity=num(quantity),
                sell_quantity=num(quantity),minimum_net=config['minimumNet'],maker_rate=maker,fee_marks=fee_marks)
            cost=sum((f.quote_quantity for f in fills),Decimal(0))
            fees={}
            for fill in fills:fees[fill.fee_asset]=fees.get(fill.fee_asset,Decimal(0))+fill.fee
            buy_fee=_fees_usdt(fees,fee_marks)
            if buy_fee is None:raise ValueError('Pair purchase fees have not been confirmed.')
            gross=price*num(quantity)-cost
            sell_fee=price*num(quantity)*maker
            net=gross-buy_fee-sell_fee
            proof.update(pairEconomics=dict(pairId=str(pair['id']),buyCostUsdt=str(cost),
                grossUsdt=str(gross),buyFeeUsdt=str(buy_fee),sellFeeEstimateUsdt=str(sell_fee),
                netEstimateUsdt=str(net),minimumNetUsdt=str(config['minimumNet']),
                feeMarks={k:str(v) for k,v in fee_marks.items()},fundingIncluded=False),
                requiresLossConfirmation=price<floor,minimumSellPrice=str(floor))
            pending=[o for o in client.open_orders_for_symbol(symbol['symbol'])['list'] if o['side']=='Buy']
            if pending:
                from .exchange.grid_margin import risk_facts
                p=next(p for p in client.position(symbol['symbol'])['list'] if p['symbol']==symbol['symbol'])
                risk=risk_facts(client,symbol['symbol'],p,instrument,taker)
                if price*(1-taker*num(risk['marginMultiplier']))<min(num(o['price']) for o in pending)+tick:
                    raise ValueError('SELL is too low relative to other pending BUY pairs.')

        else:
            sell=num(config.get('sellPrice') or (old+num(config['step'])))
            floor=_close_floor(price,num(quantity),num(config['minimumNet']),taker,maker)
            if sell<floor or sell<=price:raise ValueError(f'The planned SELL {sell} does not cover the new purchase and the minimum NET.')
            with db.connect() as c:
                batch=c.execute('SELECT quote FROM grid_extra_buy_batches WHERE id=%s',(pair['batch_id'],)).fetchone()['quote']
            target_pct=max(target_pct,num(batch['targetDistancePct']))
            delta=max(Decimal(0),(price-old)*num(quantity)*(1/num(symbol['leverage'])+taker))
            if num(batch['totalUsdt'])+delta>num(config['maxCapitalUsdt']):raise ValueError('The new price exceeds the pair\'s capital limit.')
            proof['pairSellPrice']=str(sell)
    if side=='Buy':
        if symbol.get('buy_paused') and not pair:raise ValueError('BUY on pause.')
        if fee_proof is None:
            risk=snapshot(db,client,checked,target_pct=target_pct)
        else:
            # Same evidence for the risk snapshot: no second native read, no manual-return cap.
            from .grid_margin_return import VerifiedDemoTaker
            fee_proof['riskSnapshotFee']='SAME_VERIFIED_DEMO_EVIDENCE'
            risk=snapshot(db,client,checked,target_pct=target_pct,
                fee=VerifiedDemoTaker(account_id=demo_account['id'],symbol=symbol['symbol'],taker=taker))
        p=next(p for p in client.position(symbol['symbol'])['list'] if p['symbol']==symbol['symbol'])
        current=client.open_orders_for_symbol(symbol['symbol'])['list']
        from .grid_margin_return import inventory
        from .exchange.grid_margin import stable
        if not stable(p,risk['risk']) or inventory(p,current)!=risk['inventory']:
            raise ValueError('The position or orders changed during the review. Calculate again.')
        exact=[o for o in current if str(o['orderId'])==str(native_id)]
        if (len(exact)!=1 or num(exact[0]['price'])!=old or num(exact[0]['leavesQty'])!=num(quantity)
                or num(exact[0]['cumExecQty'])!=0):
            raise ValueError('BUY has changed or started to execute. Wait for verification.')
        baseline=calculate(p,instrument,risk['risk'],current,taker,target_pct=target_pct)
        proposed=[dict(o,price=str(price)) if str(o['orderId'])==str(native_id) else o for o in current]
        projected=calculate(p,instrument,risk['risk'],proposed,taker,target_pct=target_pct)
        distance=Decimal(projected['distanceWithCurrentCollateralPct'])
        before_distance=Decimal(baseline['distanceWithCurrentCollateralPct'])
        # Same exact resting order/quantity, complete portfolio, same native
        # collateral/tiers/fees. Do not charge a pre-existing portfolio deficit
        # to a reduction that provably does not worsen any admission bound.
        non_worsening=(price<old and distance>=before_distance
            and num(projected['requiredCollateralUsdt'])<=num(baseline['requiredCollateralUsdt'])
            and num(projected['reserveUsdt'])<=num(baseline['reserveUsdt']))
        proof.update(distanceBeforeBuysPct=str(before_distance),distanceAfterBuysPct=str(distance),
            riskNonWorsening=non_worsening,riskModel='CURRENT_COLLATERAL_ALL_BUYS',
            orderMarginBeforeUsdt=str(old*num(quantity)/num(p['leverage'])),
            orderMarginAfterUsdt=str(price*num(quantity)/num(p['leverage'])))
        if distance<target_pct and not non_worsening:
            from .grid_extra_buy import ceil
            amount=ceil(num(projected['collateralDeficitUsdt'])/num(risk['risk']['marginMultiplier']),Decimal('.0001'))
            available=available_usdt(client)
            delta=max(Decimal(0),(price-old)*num(quantity)*(1/num(symbol['leverage'])+taker))
            raise MarginRequired(dict(status='MARGIN_REQUIRED',oldPrice=str(old),newPrice=str(price),
                quantity=str(quantity),symbol=symbol['symbol'],nativeOrderId=str(native_id),
                distanceBeforeBuysPct=str(before_distance),distanceAfterBuysPct=str(distance),targetPct=str(target_pct),
                riskModel='CURRENT_COLLATERAL_ALL_BUYS',
                marginRequiredUsdt=str(amount),availableUsdt=str(available),orderMarginDeltaUsdt=str(delta),
                canAddMargin=available>=amount+delta,
                **({'feeEvidence':fee_proof} if fee_proof is not None else {}),
                message='The change did not pass the risk check. The indicated amount refers to the buffer of the entire BUY grid at the current collateral, and not to the cost of this cell. The order has not changed yet.'))
        if pair:
            for peer in peers:
                if peer.get('side','Sell')=='Sell' and num(peer['price'])*(1-taker*num(risk['risk']['marginMultiplier']))<num(projected['lowestMark'])+tick:
                    raise ValueError('The new BUY price violates the protection of the other pair\'s pending sale.')

        delta=max(Decimal(0),(price-old)*num(quantity)*(1/num(symbol['leverage'])+taker))
        if available_usdt(client)<delta:raise ValueError('There are not enough free USDT to change the BUY price.')
        if not pair:
            from .grid_adaptive_ladder import step_size
            with db.connect() as c:
                levels=c.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s',
                    (symbol['run_id'],symbol['symbol'])).fetchall()
            basis=max(price,num(p['avgPrice']))
            exit_floor=max(basis+step_size(levels),_close_floor(basis,num(quantity),num(symbol['min_net_profit_usdt']),taker,maker))
            if exit_floor>=num(symbol['take_profit_price']):raise ValueError('There is no room below TP for a future SELL that meets fee and step requirements.')
            with db.connect() as c:
                initial=c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                    (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone()
            cash=rebalance_budget_margin(db,client,checked,initial,position=p,dry_run=True) if initial else None
            if not isinstance(cash,dict) or (not non_worsening and not fit_capital([dict(before=str(old),target=str(price),quantity=str(quantity))],checked,p,cash,tick)):
                raise ValueError('The grid budget and reserves of other BUY orders do not cover the new price.')
        proof['distanceAfterBuysPct']=str(distance)
    elif not pair:
        pricing=dict(checked,quantity_per_cell=num(quantity),_sell_ladder_order_id=order['id'])
        if order.get('cell_min_net_usdt') is not None:pricing['min_net_profit_usdt']=order['cell_min_net_usdt']
        floor,allowed=worker._live_safe_sell_target(client,pricing,price,paired_order_id=order.get('paired_order_id'),
            level_index=order['level_index'],tick_size=tick,
            **({'source_fill_quantity':order['source_fill_quantity']} if order.get('source_fill_quantity') is not None else {}))
        if not allowed or price<floor:raise ValueError(f'The minimum allowed SELL price is currently {floor}.')
    # Native position and risk values are never reused as a send permission.
    return dict(order=order,pair=pair,side=side,quantity=quantity,old=old,price=price,link=link,proof=proof)


def quote(worker,client,symbol,native_id,price,*,demo_fee=None):
    try:
        # Legacy callers keep the exact prior call; only the verified manual API passes a context.
        q=(preflight(worker,client,symbol,native_id,price) if demo_fee is None
           else preflight(worker,client,symbol,native_id,price,demo_fee=demo_fee))
    except MarginRequired as exc:return exc.proof  # Preview only: no amendment journal/send.
    with worker.database.connect() as c:
        row=c.execute("""INSERT INTO grid_order_price_edits(id,run_id,symbol,cycle_number,cycle_generation,
          order_id,pair_id,native_order_id,order_link_id,side,old_price,new_price,quantity,status,proof)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'QUOTED',%s) RETURNING *""",
          (uuid.uuid4(),symbol['run_id'],symbol['symbol'],symbol['cycle_number'],symbol['cycle_generation'],
           q['order']['id'] if q['order'] else None,q['pair']['id'] if q['pair'] else None,str(native_id),q['link'],q['side'],q['old'],q['price'],q['quantity'],Jsonb(q['proof']))).fetchone()
    return view(row)


def reconcile(worker,client,symbol,row):
    if row['status'] not in PENDING:return view(row)
    fact=native_fact(client,row['symbol'],row['native_order_id'],row['order_link_id'],row['side'],row['quantity'])
    actual=num(fact['price']);terminal=fact['orderStatus'] in {'Filled','Cancelled','Deactivated','Rejected'}
    if actual not in {num(row['old_price']),num(row['new_price'])} and not terminal:
        with worker.database.connect() as c:
            row=c.execute("UPDATE grid_order_price_edits SET status='UNCERTAIN',message='The exchange shows a different price; reconciliation required. No retry is submitted.',updated_at=now() WHERE id=%s RETURNING *",(row['id'],)).fetchone()
        return view(row)  # A third resting price is not confirmation or a safe rejection.

    if actual!=num(row['new_price']) and not terminal:return view(row)
    status='DONE' if actual==num(row['new_price']) else 'SETTLED'
    with worker.database.connect() as c:
        if row['order_id']:
            c.execute('UPDATE grid_orders SET price=%s,manual_price=%s,updated_at=now() WHERE id=%s',
                (actual,status=='DONE' and not terminal and not (row['proof'].get('automaticShift') or row['proof'].get('ladderRepair')),row['order_id']))
            if status=='DONE' and row['proof'].get('automaticShift'):
                c.execute('UPDATE grid_orders SET shift_response_price=%s WHERE id=%s',
                    (num(row['proof']['responsePrice']),row['order_id']))
        if row['pair_id']:
            pair=c.execute('SELECT * FROM grid_lifebuoys WHERE id=%s',(row['pair_id'],)).fetchone()
            config=dict(pair['config'])
            if row['side']=='Buy':
                # Convert legacy spacing into explicit prices; retain its old exit.
                config['sellPrice']=str(num(config.get('sellPrice') or (num(row['old_price'])+num(config['step']))))
                config['buyPrice']=str(actual);config.pop('step',None)
            else:
                if 'buyPrice' not in config:
                    buy=c.execute('SELECT price FROM grid_orders WHERE extra_buy_batch_id=%s',(pair['batch_id'],)).fetchone()
                    config['buyPrice']=str(buy['price']);config.pop('step',None)
                config['sellPrice']=str(actual)
                c.execute('UPDATE grid_lifebuoys SET sell_price=%s WHERE id=%s',(actual,pair['id']))
            c.execute('UPDATE grid_lifebuoys SET config=%s,updated_at=now() WHERE id=%s',(Jsonb(config),pair['id']))
        row=c.execute("""UPDATE grid_order_price_edits SET status=%s,proof=proof || %s,message=%s,
          updated_at=now() WHERE id=%s RETURNING *""",(status,Jsonb(dict(nativeStatus=fact['orderStatus'],confirmedPrice=str(actual))),
          'The exchange confirmed the new price.' if status=='DONE' else 'The order ended during the change; no retry is submitted.',row['id'])).fetchone()
    return view(row)


def apply(worker,client,symbol,row,*,accept_loss=False,demo_fee=None):
    if row['status']!='QUOTED':return reconcile(worker,client,symbol,row)  # never re-sourced or re-sent
    if str(row['cycle_generation'])!=str(symbol['cycle_generation']):raise ValueError('The cycle has changed. Calculate again.')
    # Fresh fee sourcing and full admission on Apply; the saved quote's feeEvidence authorizes nothing.
    q=(preflight(worker,client,symbol,row['native_order_id'],row['new_price']) if demo_fee is None
       else preflight(worker,client,symbol,row['native_order_id'],row['new_price'],demo_fee=demo_fee))
    if q['old']!=num(row['old_price']) or num(q['quantity'])!=num(row['quantity']):raise ValueError('The order has changed. A new calculation is needed.')
    if q['proof'].get('requiresLossConfirmation'):
        if accept_loss is not True or not row['proof'].get('requiresLossConfirmation'):
            raise ValueError('Confirm the pair\'s result below the minimum NET after checking the price.')
        quoted=row['proof'].get('pairEconomics',{})
        fresh=q['proof'].get('pairEconomics',{})
        if (quoted.get('pairId')!=fresh.get('pairId') or quoted.get('netEstimateUsdt') is None
                or signed_number(fresh['netEstimateUsdt'],'pair NET')<signed_number(quoted['netEstimateUsdt'],'quoted pair NET')):
            raise ValueError('The pair\'s calculated result worsened. Check the price and confirm the new calculation.')
        q['proof']['lossAccepted']=True

    worker._assert_new_live_exposure_enabled(symbol['run_id'])
    with worker.database.connect() as c:
        row=c.execute("UPDATE grid_order_price_edits SET status='SUBMITTING',proof=proof || %s,updated_at=now() WHERE id=%s AND status='QUOTED' RETURNING *",
            (Jsonb(dict(preflight=q['proof'])),row['id'])).fetchone()
    if not row:raise ValueError('The change has already been submitted.')
    try:client.amend_order(symbol['symbol'],order_id=row['native_order_id'],price=str(row['new_price']))
    except Exception as exc:
        # Even a rejection can race a fill; terminal exact facts win.
        result=reconcile(worker,client,symbol,row)
        if result['status']=='SUBMITTING' and (getattr(exc,'rejected',False) or getattr(exc,'not_sent',False)):
            with worker.database.connect() as c:
                row=c.execute("UPDATE grid_order_price_edits SET status='REJECTED',message=%s,updated_at=now() WHERE id=%s RETURNING *",(str(exc),row['id'])).fetchone()
            return view(row)
        return result
    with worker.database.connect() as c:
        row=c.execute("UPDATE grid_order_price_edits SET status='ACCEPTED',message='Request accepted; We check the price on the exchange.',updated_at=now() WHERE id=%s RETURNING *",(row['id'],)).fetchone()
    return reconcile(worker,client,symbol,row)


def reconcile_pending(worker,client,symbol):
    with worker.database.connect() as c:
        rows=c.execute("SELECT * FROM grid_order_price_edits WHERE run_id=%s AND symbol=%s AND status=ANY(%s) ORDER BY created_at",
            (symbol['run_id'],symbol['symbol'],list(PENDING))).fetchall()
    for row in rows:
        if reconcile(worker,client,symbol,row)['status'] in PENDING:return True
    return False
