"""Reserve the existing liquidation edge before sizing either trading half.

The full opening-prefix stress is an engineering cash bound, not exchange PnL
or a prediction. Native tiers and native initial-margin credits stay in adapters.
"""
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from .trading_budget import amount, grid_capital
from .grid_auto_margin import TRIGGER_PCT, PRECISION

POLICY = 'RESERVE_THEN_EQUAL_SIDES_V1'


def projection(exchange, side, entry, initial_lots, openings, leverage, fee, tick, rate, *, allow_empty=False):
    from .exchange.grid_margin import initial_margin_scenario, reduction_multiplier
    entry, lots, leverage, fee, tick, rate = map(amount, (entry,initial_lots,leverage,fee,tick,rate))
    prices=list(map(amount,openings))
    # allow_empty: a Neutral side with one cell has no further openings.
    if side not in {'Buy','Sell'} or (not prices and not allow_empty) or min(entry,lots,leverage,tick,rate,*prices)<=0 or rate>=1 or not 0<=fee<1:
        raise ValueError('The facts for the liquidation reserve have not been confirmed.')
    direction=Decimal(1) if side=='Buy' else Decimal(-1)
    adverse=(min if side=='Buy' else max)([entry]+prices)
    limit=adverse*(1-direction*TRIGGER_PCT/100)
    if limit<=0:raise ValueError('The protection boundary is unconfirmed.')
    base=initial_margin_scenario(exchange,entry,adverse,leverage)*lots
    size=lots;cost=entry*lots;paid=cost*fee;credit=Decimal(0);required=Decimal(0)
    for index in range(len(prices)+1):
        needed=direction*(cost-size*limit)+size*limit*(rate+fee)+paid+size*tick-credit
        required=max(required,needed)
        if index<len(prices):
            p=prices[index];size+=1;cost+=p;paid+=p*fee
            credit+=initial_margin_scenario(exchange,p,adverse,leverage)
    reserve=max(Decimal(0),required-base)*max(Decimal(1),reduction_multiplier(exchange,fee,direction))
    return reserve


def sizing(client, plan, instrument):
    from .grid_position_build import full_risk_plan
    selected_plan = plan
    plan = full_risk_plan(plan)
    from .exchange.grid_budget import maintenance_bound
    short=plan.get('gridType')=='SHORT'
    budget=amount(plan['budget'] if short else plan['investmentUsdt'])
    entry=amount(plan['entryReference'] if short else plan['centerPrice'])
    leverage=amount(plan['leverage']);prices=list(map(amount,plan['prices']))
    center=int(plan['centerIndex'] if short else plan['buyCells'])
    old_qty=amount(plan['quantity'] if short else plan['qtyPerCell'])
    initial=amount(plan['entryQuantity'] if short else plan['initialMarketQty'])
    lots=initial/old_qty
    openings=prices[center+1:] if short else list(reversed(prices[:center]))
    fee=max(amount(plan['makerFeeRate']),amount(plan['takerFeeRate']))
    tick=amount(instrument['priceFilter']['tickSize']);step=amount(instrument['lotSizeFilter']['qtyStep'])
    # Existing lot is an upper bound; native tier coverage includes the same
    # full inventory plus the existing protective edge, without future deduction.
    maximum=(initial+old_qty*len(openings))*max([entry]+openings)*(1+TRIGGER_PCT/100)
    rate=maintenance_bound(client,plan['symbol'],instrument,maximum,leverage)
    reserve_unit=projection(client.exchange,'Sell' if short else 'Buy',entry,lots,openings,leverage,fee,tick,rate)
    first=grid_capital(entry*lots,leverage,fee,fee)
    second=grid_capital(sum(openings,Decimal(0)),leverage,fee,fee)
    qty=min(old_qty,(budget/(2*max(first,second)+reserve_unit)/step).to_integral_value(rounding=ROUND_FLOOR)*step)
    while qty>0:
        reserve=(qty*reserve_unit).quantize(PRECISION,rounding=ROUND_CEILING)
        half=(budget-reserve)/2
        if qty*max(first,second)<=half:break
        qty-=step
    if qty<=0:raise ValueError('After the liquidation reserve, the budget does not cover the two sides of the Grid.')
    allocation = (selected_plan.get('config',{}).get('_reserveAllocationPolicy') if short else
                  (selected_plan.get('geometryParameters') or {}).get('reserveAllocationPolicy'))
    return dict(policy=POLICY,allocationPolicy=allocation or 'UPFRONT_FULL_RESERVE_V1',quantity=str(qty),liquidationReserveUsdt=str(reserve),
        tradingBudgetUsdt=str(budget-reserve),positionBudgetUsdt=str(half),openingBudgetUsdt=str(half),splitPct='50',
        edgePct=str(TRIGGER_PCT),nativeMaintenanceRateBound=str(rate),nativeMaximumNotionalBound=str(maximum),
        positionCapitalUsdt=str(qty*first),openingCapitalUsdt=str(qty*second),
        unallocatedTradingUsdt=str(budget-reserve-qty*(first+second)),
        collateralTargetUsdt=str(qty*entry*lots/leverage+reserve),
        basis='ALL_OPENING_PREFIXES_NATIVE_TIERS_CONSERVATIVE_FEES_ZERO_FUTURE_DEDUCTION')


def apply_short(client,config,instrument,ticker,fee,available,**kwargs):
    from .grid_short import plan_short
    from .grid_progressive_reserve import POLICY as PROGRESSIVE, LEGACY
    config={**config,'_reserveAllocationPolicy':config.get('_reserveAllocationPolicy',PROGRESSIVE if config.get('positionBuildMode')=='GRADUAL' else LEGACY)}
    from .grid_net_diagnostic import NetProfitError
    try:
        plan=plan_short(config,instrument,ticker,fee,available,**kwargs)
    except NetProfitError as original:
        # A failed minimum must still be explained using the reserve-sized lot.
        # This local sizing probe is never returned as an executable quote.
        if kwargs.get('held_quantity') is not None or kwargs.get('confirmed_fill'):
            raise
        try:
            plan=plan_short({**config,'minNetProfitUsdt':'0'},instrument,ticker,fee,available,**kwargs)
        except ValueError:
            raise original
        if plan.get('budgetAllocation') != 'BALANCED_SIDES_V1':
            raise original
    if kwargs.get('held_quantity') is not None or kwargs.get('confirmed_fill') or plan.get('budgetAllocation')!='BALANCED_SIDES_V1':return plan
    proof=sizing(client,plan,instrument)
    config={**config,'_reserveFirst':proof}
    return plan_short(config,instrument,ticker,fee,available,fixed_qty=amount(proof['quantity']),**kwargs)


def apply_long(client,config,row,facts,plan):
    from .multi_grid import calculate_symbol
    seen=set()
    while plan.get('normal') and plan.get('budgetAllocation')=='BALANCED_SIDES_V1':
        signature=(plan['qtyPerCell'],tuple(plan['prices']))
        if signature in seen:raise ValueError('Could not reconcile the reserve with order-ladder rounding.')
        seen.add(signature)
        proof=sizing(client,plan,facts['instrument'])
        rebuilt=calculate_symbol(config,row,{**facts,'reserveFirst':proof})
        if (not rebuilt['normal'] or (amount(rebuilt['qtyPerCell'])==amount(proof['quantity']) and rebuilt['prices']==plan['prices'])):
            return rebuilt
        plan=rebuilt
    return plan


def validate_fixed(client,plan,instrument):
    proof=plan.get('reserveFirst') or plan.get('budgetSplit') or {}
    if proof.get('policy')!=POLICY:raise ValueError('Recalculate the Grid: the reserve must be allocated before the 50/50 split.')
    fresh=sizing(client,plan,instrument)
    q=amount(plan['quantity'] if plan.get('gridType')=='SHORT' else plan['qtyPerCell'])
    # The fresh reserve replaces the planned one. The
    # price moving by a few ticks between the calculation and the entry is NOT a reason to refuse the
    # start: the saved lot stays, the grid is built from the actual entry and the market, and what does
    # not fit the budget or the 3% edge is frozen at the tail (centre first). The 3% edge checks that
    # follow at the real entry price stay the only gate.
    updated={**proof,**{k:v for k,v in fresh.items() if k!='quantity'},'quantity':str(q)}
    plan['reserveFirst' if plan.get('reserveFirst') else 'budgetSplit']=updated
    return updated


def startup_total(proof):
    """Money moved into the position margin after entry: liquidation reserve + configured margin buffer."""
    proof = proof or {}
    return amount(proof.get('liquidationReserveUsdt') or '0') + amount(proof.get('marginBufferUsdt') or '0')
