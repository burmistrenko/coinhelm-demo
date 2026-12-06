"""LONG consumes the same cash window as SHORT. The only native write here is the tail freeze
(Demo), through the existing BUY-pause cancel with exchange proof."""
from decimal import Decimal, ROUND_CEILING

from .trading_budget import balanced_long, grid_capital, paired_quantity
from .trading_budget import amount as number
from decimal import Decimal
ZERO = Decimal(0)
from .exchange.bybit import BybitError


def check_entry(symbol, entry, prices):
    if not balanced_long(symbol):
        return
    from .grid_geometry import buy_count
    quantity = number(symbol['quantity_per_cell'])
    initial = number(symbol['initial_market_quantity'])
    budget = number(symbol['investment_usdt'])
    maker, taker = number(symbol['maker_fee_rate']), number(symbol['taker_fee_rate'])
    paired_quantity(budget,
        grid_capital(number(entry) * initial / quantity, symbol['leverage'], maker, taker),
        grid_capital(sum(map(number, prices[:buy_count(symbol)]), Decimal(0)), symbol['leverage'], maker, taker),
        quantity, fixed=quantity)


def admit(worker, client, symbol, order_id, price, quantity):
    if not balanced_long(symbol):
        return True
    from .exchange.grid_margin import risk_facts, stable
    from .grid_balanced_budget import window
    from .grid_adaptive_ladder import step_size, free_sell_price
    from .multi_grid import _close_floor, _free_usdt
    from .trading_budget import available_after_reservations
    try:
        from .grid_progressive_reserve import enabled as progressive,pending_long
        if progressive(symbol) and pending_long(worker.database,client,symbol):return False
        rows = client.position(symbol['symbol']).get('list')
        if not isinstance(rows,list) or len(rows)!=1:
            raise ValueError('The exchange did not confirm the only LONG position.')
        position=rows[0]
        from .grid_position_build import gradual,long_flat_admission
        if gradual(symbol) and number(position['size'])==0:
            return long_flat_admission(worker,client,symbol,order_id,price,quantity)
        if position.get('side')!='Buy' or str(position.get('positionIdx'))!='0' or number(position['leverage'])!=number(symbol['leverage']):
            raise ValueError('The direction or leverage of the LONG position is not confirmed.')
        opened=client.open_orders_for_symbol(symbol['symbol']).get('list')
        if not isinstance(opened,list):raise ValueError('Open orders are unconfirmed.')
        with worker.database.connect() as db:
            orders=db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
            levels=db.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY level_index',
                (symbol['run_id'],symbol['symbol'])).fetchall()
            run=db.execute('SELECT trading_mode FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        active=[o for o in orders if o['side']=='Buy' and o['role']=='CELL_BUY' and o['status'] not in
            {'FILLED','CANCELLED','REJECTED','POST_ONLY_REPLACED','BUY_PAUSE_CANCELLED'}]
        if progressive(symbol) and any(o['status']=='PARTIALLY_FILLED' for o in active):
            raise ValueError('First, confirm the partial BUY fill.')
        if not symbol.get('buy_paused'):  # Live as well
            # a tail freeze whose cancel was not proved yet is finished here (same proof).
            for o in [o for o in active if o['status']=='PAUSE_CANCEL_REQUESTED']:
                worker._pause_one_buy(client,o,replacement_status='WAITING_POST_ONLY')
                o['status']='BUY_PAUSE_CANCELLED'
            active=[o for o in active if o['status']!='BUY_PAUSE_CANCELLED']
        if any(o['status'] in {'SUBMISSION_UNCERTAIN','SUBMITTING','UNCERTAIN','CANCEL_REQUESTED','PAUSE_CANCEL_REQUESTED'} for o in active):
            raise ValueError('First, we confirm the previous BUY order.')
        by_native={str(o['exchange_order_id']):o for o in active if o.get('exchange_order_id')}
        proposal=[]
        for native in opened:
            if native.get('side')!='Buy':continue
            local=by_native.get(str(native.get('orderId')))
            if not local or native.get('orderLinkId')!=local['order_link_id'] or native.get('reduceOnly') is not False:
                raise ValueError('There is an unconfirmed opening order on the pair.')
            q=number(native['leavesQty'])
            if q<=0:raise ValueError('The BUY balance is not confirmed.')
            proposal.append(dict(id=str(local['id']),target=str(native['price']),quantity=str(q)))
        if any(str(v['id'])==str(order_id) for v in proposal):
            raise ValueError('This BUY order is already on the exchange; We check its status.')
        instrument=client.instrument_info(symbol['symbol'])['list'][0]
        taker=number(symbol['taker_fee_rate']);maker=number(symbol['maker_fee_rate'])
        try:
            rates=client.fee_rate(symbol['symbol'])['list']
            if len(rates)!=1 or rates[0].get('symbol')!=symbol['symbol']:
                raise ValueError('The fee of this pair is not confirmed.')
            maker=max(maker,number(rates[0]['makerFeeRate']));taker=max(taker,number(rates[0]['takerFeeRate']))
        except BybitError as exc:
            if client.exchange!='BYBIT' or run['trading_mode']!='DEMO' or getattr(exc,'ret_code',None)!=10001:
                raise
            # Existing explicit Demo tariff, never claimed as a native fee fact.
            if min(maker,taker)<=0:raise ValueError('The positive Demo fee rate has not been confirmed.')

        risk=risk_facts(client,symbol['symbol'],position,instrument,taker)
        demo=run['trading_mode']=='DEMO'
        proposal.sort(key=lambda v:number(v['target']),reverse=True)
        proposal.append(dict(id=str(order_id),target=str(price),quantity=str(quantity)))
        budget=number(symbol['investment_usdt'])
        if demo:
            # Checks go from the centre outward; the new BUY takes its
            # place by price, not the end of the list.
            proposal.sort(key=lambda v:number(v['target']),reverse=True)
            # Profit of closed pairs already confirmed by the exchange joins the budget.
            earned=sum((number(o['closed_pnl_usdt']) for o in orders if o['role']=='CELL_SELL'
                        and o['status']=='FILLED' and o.get('closed_pnl_usdt') is not None),ZERO)
            budget+=max(ZERO,earned)
        # Resting order IM is already removed from native available USDT.
        available=_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN')
        if available_after_reservations(available) is None or available < grid_capital(number(price)*number(quantity),symbol['leverage'],maker,taker):
            raise ValueError('Free USDT after reserves is not enough to BUY.')
        spacing=step_size(levels);tick=number(instrument['priceFilter']['tickSize'])
        occupied=[number(o['price']) for o in opened if o.get('side')=='Sell']
        # Model every selected fill and its profitable response below saved TP.
        def closing_check(selected):
            q=number(position['size']);cost=q*number(position['avgPrice']);taken=list(occupied)
            for item in selected:
                size=number(item['quantity']);p=number(item['target']);q+=size;cost+=size*p
                from .grid_pair_step import enabled as source_step_enabled, quoted
                if source_step_enabled(symbol):
                    target = quoted(p, symbol['geometry_parameters']['stepPct'], tick, size, maker, taker, symbol['min_net_profit_usdt'], direction=1)
                    if target >= number(symbol['take_profit_price']):
                        raise ValueError('The exact pair target must be below the separate TP.')
                    continue
                minimum=_close_floor(cost/q,size,number(symbol['min_net_profit_usdt']),taker,maker)
                base=max(p+spacing,minimum)
                base=(base/tick).to_integral_value(rounding=ROUND_CEILING)*tick
                target=free_sell_price(base,spacing,taken,tick)
                if target>=number(symbol['take_profit_price']):
                    raise ValueError('We need a free SELL response level before TP.')
                taken.append(target)
        if progressive(symbol):
            from .grid_progressive_reserve import window as progressive_window,fund_long
            fitted=progressive_window(position,instrument,risk,proposal,taker,budget,
                closing_check=closing_check,resting=len(proposal)>1)
            if fitted['addition']>0:
                return fund_long(worker,client,symbol,position,fitted['addition'])
        else:
            fitted=window(position,instrument,risk,proposal,taker,budget,closing_check=closing_check)
        if fitted['count']!=len(proposal):
            mine=next(i for i,v in enumerate(proposal) if str(v['id'])==str(order_id))
            if demo and mine<fitted['count']:
                # This BUY is nearer the centre than BUYs already on the exchange that do not
                # fit; those farthest in the tail are cancelled with exchange proof and wait on their
                # own levels with the same lot. This BUY goes out on the next pass.
                tail=[v for v in proposal[fitted['count']:] if str(v['id'])!=str(order_id)]
                reason=('Frozen · tail: the grid budget and the 3% protection do not fit all BUYs; those nearest the centre are placed first. It returns to its own level with the same volume when the budget allows.')
                by_id={str(o['id']):o for o in active}
                for item in tail:
                    worker._pause_one_buy(client,by_id[str(item['id'])],replacement_status='WAITING_POST_ONLY')
                    with worker.database.connect() as db:
                        frozen=db.execute("SELECT id FROM grid_orders WHERE pause_replaces_id=%s",(item['id'],)).fetchone()
                    from .grid_worker import _waiting_reason
                    _waiting_reason(worker.database,frozen['id'] if frozen else item['id'],reason)
                raise ValueError('Freeing the budget: the farthest tail BUYs are frozen; this BUY goes out on the next pass.')
            raise ValueError(fitted.get('deferredReason') or 'The next BUY failed the budget and 3% liquidation-buffer check.')
        fresh=client.position(symbol['symbol'])['list'][0]
        if not stable(fresh,risk) or any(number(fresh[k])!=number(position[k]) for k in ['size','avgPrice','leverage']):
            raise ValueError('The position has changed; updating the BUY budget.')
    except (BybitError,ValueError,KeyError,TypeError,AttributeError,ArithmeticError) as exc:
        message='BUY is awaiting budget verification: '+str(exc)
        with worker.database.connect() as db:
            db.execute('UPDATE grid_run_symbols SET error_text=%s WHERE run_id=%s AND symbol=%s',
                (message,symbol['run_id'],symbol['symbol']))
        # the reason also stays on the waiting order itself (shown in the card).
        from .grid_worker import _waiting_reason
        _waiting_reason(worker.database,order_id,message)
        return False
    with worker.database.connect() as db:
        db.execute("UPDATE grid_run_symbols SET error_text=NULL WHERE run_id=%s AND symbol=%s AND error_text LIKE 'BUY is awaiting budget verification:%%'",
            (symbol['run_id'],symbol['symbol']))
    return True
