"""Pure shared response-ladder admission, before any opening exposure."""
from decimal import Decimal, ROUND_CEILING
from .trading_budget import amount

AUTO_LAYOUT = 'ALL_OPENING_RESPONSES_V1'


def response_layout(side, average, size, closing_prices, openings, *, prices, tick, minimum, maker, taker, tp=None, closing_strategy="POSITION_AVERAGE", pair_close_policy=None, step_pct=None, allow_flat=False):
    from .grid_adaptive_ladder import step_size, free_sell_price
    from .multi_grid import _close_floor
    from .grid_short import closing_buy_price
    average,size,tick,minimum,maker,taker=map(amount,(average,size,tick,minimum,maker,taker))
    if side not in {'Buy','Sell'} or min(average,tick)<=0 or size<0 or (size==0 and not allow_flat):
        raise ValueError('The starting position for two ladders has not been confirmed.')
    occupied=list(map(amount,closing_prices));responses=[]
    step=step_size([{'price':p} for p in prices])
    for opening in openings:
        q=amount(opening['quantity']);p=amount(opening['target'])
        if min(q,p)<=0:raise ValueError('The opening cell is not confirmed.')
        average=(average*size+q*p)/(size+q);size+=q
        close_q=amount(opening.get('closingQuantity',q))
        base=amount(opening.get('response',p+step if side=='Buy' else p-step))
        if closing_strategy == 'SOURCE_PAIRS_V1' and pair_close_policy == 'ACTUAL_SOURCE_STEP_V1':
            from .grid_pair_step import quoted
            target = quoted(p, step_pct, tick, close_q, maker, taker, minimum, direction=-1 if side=='Sell' else 1)
            if tp is not None and (target <= amount(tp) if side=='Sell' else target >= amount(tp)):
                raise ValueError('The exact pair target does not fit before the separate TP.')
            # Equal source fills legitimately produce equal close prices.
            responses.append(target)
            continue
        if side=='Sell':
            plan=dict(prices=prices,priceTick=str(tick),takeProfitPrice=str(tp if tp is not None else tick),config=dict(minNetProfitUsdt=str(minimum), closingStrategy=closing_strategy))
            target=closing_buy_price(plan,average,close_q,base,occupied,maker,taker,source_price=p)
        else:
            base=max(base,_close_floor(p if closing_strategy == "SOURCE_PAIRS_V1" else average,close_q,minimum,taker,maker))
            base=(base/tick).to_integral_value(rounding=ROUND_CEILING)*tick
            target=free_sell_price(base,step,occupied,tick)
            if tp is not None and target>=amount(tp):
                raise ValueError('There is no room for a reciprocal SELL before TP. No entry allowed.')
        occupied.append(target);responses.append(target)
    return responses


def startup_projection(client, plan, instrument):
    from .grid_position_build import full_risk_plan
    plan = full_risk_plan(plan)
    from .exchange.grid_budget import maintenance_bound
    from .trading_budget import startup_edge_projection
    from .grid_auto_margin import TRIGGER_PCT
    short=plan.get('gridType')=='SHORT'
    prices=list(map(amount,plan['prices']))
    if short:
        center=int(plan['centerIndex']);entry=amount(plan['entryReference'])
        initial=amount(plan['entryQuantity']);cell=amount(plan['quantity']);first=prices[center+1]
    else:
        center=int(plan['buyCells']);entry=amount(plan['centerPrice'])
        initial=amount(plan['initialMarketQty']);cell=amount(plan['qtyPerCell']);first=prices[center-1]
    leverage=amount(plan['leverage'])
    maximum=(initial+cell)*max(entry,first)*(1+TRIGGER_PCT/100)
    rate=maintenance_bound(client,plan['symbol'],instrument,maximum,leverage)
    result=startup_edge_projection('Sell' if short else 'Buy',entry,initial,first,cell,
        leverage,plan['makerFeeRate'],plan['takerFeeRate'],instrument['priceFilter']['tickSize'],rate)
    result.update(nativeMaintenanceRateBound=str(rate),feeBasis=plan.get('feeSource',plan.get('makerFeeSource')))
    return result


def validate_short_start(client, plan, instrument):
    from .grid_reserve_first import validate_fixed
    validate_fixed(client,plan,instrument)
    from .grid_short import validate_opening_closes
    center=int(plan['centerIndex'])
    from .grid_position_build import gradual
    count = max(0, int(amount(plan['entryQuantity']) / amount(plan['quantity'])) - 1) if gradual(plan) else center
    validate_opening_closes(plan,amount(plan['entryReference']),amount(plan['entryQuantity']),
        [dict(price=p) for p in plan['prices'][center-count:center]],
        [dict(target=plan['prices'][center+1],quantity=plan['quantity'],response=plan['prices'][center])],
        amount(plan['makerFeeRate']),amount(plan['takerFeeRate']))
    plan['initialEdgeProjection']=startup_projection(client,plan,instrument)
    plan['requiresTwoSidedStart']=True
    return plan
