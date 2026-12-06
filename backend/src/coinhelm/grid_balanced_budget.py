"""Equal side budgets; native margin counted once across fills.

A deterministic limit-fill scenario, not a prediction. 3% is a protective edge,
not a collateral allocation target. Manual margin-return policy stays separate.
"""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from .grid_ledger import number
from .grid_auto_margin import TRIGGER_PCT
from .grid_position_risk import liquidation,position_direction,tier
from .exchange.grid_margin import (neutral_margin_collateral,projection_brackets,
    initial_margin_scenario,reduction_multiplier)

from .trading_budget import POLICY, side_budgets, grid_capital
ZERO=Decimal(0)


def enabled(plan):
    return plan.get('budgetAllocation')==POLICY


def opening_layout(run,position,orders,book,tick,*,reanchor=False):
    """Resting orders retain prices; deferred SELLs receive fresh passive rungs."""
    from .grid_adaptive_ladder import step_size,free_sell_price,free_buy_price
    side=position['side'];tick=number(tick,'tick')
    bid,ask=(number(book[k][0][0],'book') for k in ('b','a'))
    if not 0<bid<ask or tick<=0:raise ValueError('The exchange has not confirmed the order book for placement.')
    step=step_size([{'price':p} for p in run['plan']['prices']])
    opening=[o for o in orders if o['kind']=='CELL' and o['side']==side and o['status'] not in {'FILLED','CANCELLED','REJECTED'}]
    if any(o['status'] not in {'OPEN','WAITING'} or o.get('pending_price') is not None for o in opening):
        raise ValueError('We confirm previously submitted orders.')
    physical=[o for o in opening if o['status']=='OPEN']
    occupied=[number(o['price'],'price') for o in physical]
    # A partly filled fragment keeps its logical interval and remaining size.
    pending=sorted([o for o in opening if o['status']=='WAITING'],key=lambda o:(number(o['price'],'price')*(1 if side=='Sell' else -1),str(o['id'])))
    response={str(o['id']):o.get('response_price') for o in physical}
    targets={str(o['id']):number(o['price'],'price') for o in physical}
    average=number(position['avgPrice'],'average')
    anchor=(max(average+step,ask) if side=='Sell' else min(average-step,bid))
    if reanchor:
        if any(number(o['executed_quantity'],'filled')!=ZERO for o in physical):
            raise ValueError('A cell whose order is filling cannot be repriced.')
        occupied=[]
        pending=sorted(opening,key=lambda o:(number(o['price'],'price')*(1 if side=='Sell' else -1),str(o['id'])))
    for o in pending:
        from .grid_directional_strategy import paired
        base=number(o['price'],'pair target') if paired(run['plan']) else anchor
        from .grid_pair_step import enabled as source_step_enabled
        target=base if source_step_enabled(run['plan']) else (free_sell_price if side=='Sell' else free_buy_price)(base,step,occupied,tick)
        targets[str(o['id'])]=target
        response[str(o['id'])]=target-step if side=='Sell' else target+step
        occupied.append(target)
    result=[]
    for o in opening:
        q=number(o['quantity'],'quantity')-number(o['executed_quantity'],'executed')
        if q<=0:raise ValueError('The unfilled remainder of the opening order is unconfirmed.')
        result.append(dict(id=str(o['id']),nativeId=str(o['exchange_order_id'] or f"waiting:{o['id']}"),
            side=side,target=str(targets[str(o['id'])]),before=str(o['price']),quantity=str(q),
            response=str(response[str(o['id'])] or (targets[str(o['id'])]-step if side=='Sell' else targets[str(o['id'])]+step))))
    # Existing commitments are considered before new, unsubmitted intentions.
    result=sorted(result,key=lambda v:(0 if next(o for o in opening if str(o['id'])==v['id'])['status']=='OPEN' else 1,
        number(v['target'],'target')*(1 if side=='Sell' else -1),v['id']))
    keys={str(o['id']):f"cell:{o['interval_index']}" for o in opening}
    groups={}
    for item in result:
        key=keys[item['id']];groups.setdefault(key,len(groups)+1)
        item.update(rank=groups[key],rungKey=key)
    return result,step


def window(position,instrument,risk,proposal,taker,budget,*,closing_check=None,allow_return=False,allow_addition=False):
    """Largest affordable whole prefix, with a confirmed-return requirement.

    Order initial margin migrates into position margin after a modeled fill;
    the same cash is never added as both a full future-position top-up and an
    order reserve. All fill prefixes and the unfilled adverse-price case keep
    the existing critical 3% edge. Fees are conservatively bounded separately.
    """
    if risk['exchange'] not in {'BINANCE','BYBIT'}:raise ValueError('The exchange model has not been confirmed.')
    q,avg,mark,liq,lev=(number(position[k],k) for k in ('size','avgPrice','markPrice','liqPrice','leverage'))
    tick=number(instrument['priceFilter']['tickSize'],'tick');taker=number(taker,'taker')
    cash=neutral_margin_collateral(risk['exchange'],position);effective=number(risk['collateral'],'collateral')
    multiplier=number(risk['marginMultiplier'],'native multiplier');direction=position_direction(position['side'])
    if min(q,avg,mark,lev,tick,multiplier)<=0 or not 0<=taker<1:raise ValueError('Budget distribution parameters have not been confirmed.')
    if abs(liquidation(q,q*avg,effective,risk['currentBrackets'],direction=direction)-liq)>tick:
        raise ValueError('The collateral model is at odds with the exchange.')
    fee=max(taker,number(risk.get('marginCloseReserveRate','0'),'native fee reserve'))
    debit=max(Decimal(1),multiplier,reduction_multiplier(risk['exchange'],taker,direction))
    best=None;reason=None;code=None
    for count in range(len(proposal)+1):
        selected=proposal[:count]
        if count and closing_check:
            try:closing_check(selected)
            except ValueError as exc:reason=str(exc);code='CLOSING_ROOM';break
        prices=[number(v['target'],'target') for v in selected]
        adverse=(max if direction<0 else min)([mark]+prices)
        limit=adverse*(1-direction*TRIGGER_PCT/100)
        maximum_notional=(q+sum((number(v['quantity'],'qty') for v in selected),ZERO))*max([avg,mark]+prices)
        tier(risk['brackets'],maximum_notional)
        reachable=[b for b in risk['brackets'] if number(b['notionalFloor'],'floor')<=maximum_notional]
        if lev>min(number(b['initialLeverage'],'native maximum leverage') for b in reachable):
            reason='With the next order, the selected leverage would exceed the exchange limit for the new position size.';code='NATIVE_TIER';break

        reserve=sum((grid_capital(number(v['target'],'target')*number(v['quantity'],'qty'),lev,fee,fee) for v in selected),ZERO)
        required_return=max(ZERO,cash+reserve-budget).quantize(Decimal('.0001'),rounding=ROUND_CEILING)
        if required_return and not allow_return:
            reason='Available budget reserves are tied up in position collateral; confirmed reallocation is required.';code='REALLOCATION';break
        # Minimum base collateral for every possible fill prefix. Credit only
        # exchange-specific initial margin, never unfilled trading profits.
        required_base=ZERO;size=q;cost=q*avg;credit=ZERO;opening_fee=ZERO
        for k in range(count+1):
            brackets=projection_brackets(risk,size*max(avg,adverse,limit))
            rate,deduction=tier(brackets,size*limit)
            critical=direction*(cost-size*limit)+max(ZERO,size*limit*rate-deduction)+opening_fee+size*limit*taker+size*tick
            # A native accepted position need not hold the full current initial
            # margin plus another closing-fee buffer in its isolated wallet.
            # New order IM is funded separately; the position is bounded by
            # the modeled maintenance/fee/3% requirement, not duplicated IM.
            required_base=max(required_base,critical-credit)
            if k<count:
                v=selected[k];p=number(v['target'],'target');amount=number(v['quantity'],'qty')
                credit+=amount*initial_margin_scenario(risk['exchange'],p,adverse,lev)*multiplier
                opening_fee+=p*amount*taker;size+=amount;cost+=p*amount
        maximum_return=max(ZERO,(effective-required_base)/debit).quantize(Decimal('.0001'),rounding=ROUND_FLOOR)
        addition=ZERO
        if required_base>effective and allow_addition and not required_return:
            from .exchange.grid_margin import addition_capacity
            addition=((required_base-effective)/multiplier).quantize(Decimal('.0001'),rounding=ROUND_CEILING)
            capacity=addition_capacity(risk['exchange'],position,instrument)
            if cash+addition+reserve>budget or (capacity is not None and addition>capacity):
                reason='The budget does not cover the required margin top-up and all opening orders.';code='BUDGET';break
        if (required_base>effective and not addition) or required_return>maximum_return:
            reason=f"The next {'SELL' if direction<0 else 'BUY'} would bring the position close to the 3% protection boundary; further size increases are waiting for the buffer to recover.";code='EDGE_3';break
        if required_return>cash:
            reason='There is not enough free budget for the next order.';code='BUDGET';break
        best=dict(count=count,selected=selected,addition=addition,returnAmount=required_return,
            capital=cash+addition-required_return+reserve,orderReserve=reserve,
            minimumCollateral=required_base,maximumReturn=maximum_return,analysis={'edgePct':str(TRIGGER_PCT)})
    if best is None:raise ValueError(reason or 'The position reached the 3% protection boundary; further increases are stopped.')
    if reason:best.update(deferredReason=reason,deferredCode=code)
    return best
