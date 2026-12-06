"""Explicit user-confirmed isolated collateral return, never an order or replay."""
import uuid
import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from psycopg.types.json import Jsonb
from .exchange.bybit import BybitError
from .grid_position_risk import liquidation, num, position_direction, tier
from .exchange.grid_margin import (risk_facts, projection_brackets, proven_zero_liquidation, reduction_multiplier,
                                   manual_return_capacity)

ZERO=Decimal(0)
MINIMUM_TARGET=Decimal('3')  # Shared minimum (only 3%, the 6% floor is gone); manual quote can retain more.
PENDING=('SUBMITTING','ACCEPTED','UNCERTAIN')
STALE='The position or market is changing during calculation. Calculate again.'


@dataclass(frozen=True)
class DemoManualReturn:
    """Server-verified Demo manual-return context.

    Only grid_margin_return_api.handle builds it, from the account/run rows it reads under its
    own locks. Request payloads, saved JSON and client base URLs never create one. Without it
    (Live, unmarked, automatic shift/reseed/ladder/budget callers) the legacy path is exact.
    """
    account_id: str
    exchange: str
    trading_mode: str = 'DEMO'


def demo_manual_return(account):
    """Verified account row -> Demo context, or None (legacy) for every non-Demo account."""
    if not account or account.get('trading_mode') != 'DEMO':
        return None
    if account.get('exchange') not in ('BINANCE', 'BYBIT') or not account.get('id'):
        raise ValueError('Unknown margin adapter.')
    return DemoManualReturn(account_id=str(account['id']), exchange=account['exchange'])


def _manual(manual, client):
    if manual is None:
        return None
    if not isinstance(manual, DemoManualReturn) or manual.trading_mode != 'DEMO':
        raise ValueError('Unknown margin adapter.')  # never a caller flag or a dict
    if manual.exchange != getattr(client, 'exchange', None):
        raise ValueError('Unknown margin adapter.')
    return manual


def demo_return_fee(client, symbol, manual):
    """Bybit Demo manual return: the existing approved policy (fee_evidence.require_fee), same account only."""
    store = vars(client).get('_coinhelm_fee_store')
    if (not store or str(store[1]) != manual.account_id or store[2] != manual.exchange
            or store[3] != 'DEMO'):
        raise ValueError('fee not confirmed.')
    from .exchange.fee_evidence import require_fee
    fee = require_fee(client, symbol, 'DEMO')  # rate limit propagates; missing evidence raises
    if fee.get('symbol') not in (None, symbol):
        raise ValueError('fee not confirmed.')
    return fee


@dataclass(frozen=True)
class VerifiedDemoTaker:
    """taker already sourced for a verified Bybit Demo manual order-price check.

    Only grid_order_price.preflight builds it, from grid_extra_buy.demo_fee_facts (existing Demo
    fee policy, max(evidenced,saved plan)) after its ManualDemoFee context was validated. It only
    replaces the snapshot's second native fee_rate read. It is NOT a DemoManualReturn: no manual
    return cap, no native capacity, no liquidation/admission/freshness change.
    """
    account_id: str
    symbol: str
    taker: Decimal


def _verified_taker(fee, client, symbol):
    store = getattr(client, '_coinhelm_fee_store', None)
    if (not isinstance(fee, VerifiedDemoTaker) or getattr(client, 'exchange', None) != 'BYBIT'
            or not isinstance(store, tuple) or len(store) != 4 or str(store[1]) != fee.account_id
            or store[2] != 'BYBIT' or store[3] != 'DEMO' or fee.symbol != symbol['symbol']
            or not isinstance(fee.taker, Decimal) or not fee.taker.is_finite() or not ZERO <= fee.taker < 1):
        raise ValueError('fee not confirmed.')
    return max(fee.taker, num(symbol['taker_fee_rate']))  # same max(evidence,saved) as the native branch


def native_bound(removable, size, adverse_mark, taker, tick, factor):
    """Additional native maximum minus the EXISTING closing-fee and quantity*tick reserve terms."""
    closing = size*adverse_mark*taker
    ticks = size*tick
    bound = (max(ZERO, num(removable)-closing-ticks)/factor).quantize(Decimal('.0001'), rounding=ROUND_DOWN)
    return bound, closing, ticks


def inventory(position, orders):
    side = position.get('side', 'Buy')
    levels = sorted([[str(o['orderId']), str(num(o['price'])), str(num(o['leavesQty']))]
                     for o in orders if o['side']==side])
    result = dict(size=str(num(position['size'])),average=str(num(position['avgPrice'])),
                  leverage=str(num(position['leverage'])))
    if side == 'Buy':
        return {**result, 'buys': levels}
    return {**result, 'side': side, 'entryOrders': levels}


def calculate(position,instrument,risk,orders,taker,*,target_pct='3',stress_mark=None,native_cap=None):
    pct=num(target_pct)
    if not MINIMUM_TARGET<=pct<=100:raise ValueError('Distance to liquidation must be from 3% to 100%.')
    target=pct/100
    q,avg,mark,liq=map(num,(position['size'],position['avgPrice'],position['markPrice'],position['liqPrice']))
    wallet=num(risk['collateral']);tick=num(instrument['priceFilter']['tickSize']);leverage=num(position['leverage'])
    taker=num(taker)
    direction = position_direction(position.get('side'))
    if (str(position.get('positionIdx'))!='0' or min(q,avg,mark,tick,leverage)<=0
            or direction*(mark-liq)<=0 or not ZERO<=taker<1):
        raise ValueError('Margin return requires a confirmed Isolated One-way position and liquidation price.')
    modeled=liquidation(q,q*avg,wallet,risk['currentBrackets'],direction=direction)
    if liq==0 and (direction!=1 or risk['exchange']!='BINANCE' or not proven_zero_liquidation(position) or modeled!=0):
        raise ValueError('A zero liquidation price has not been confirmed by the exchange.')
    if abs(modeled-liq)>tick:raise ValueError('The liquidation model does not match the exchange data.')
    entries=[]
    for o in orders:
        if o['side']!=position['side']:continue
        if o.get('reduceOnly') is not False or o.get('orderType',o.get('type'))!='Limit' or o.get('orderStatus') not in {'New','PartiallyFilled'}:
            raise ValueError('An open limit order to increase a position has not been confirmed.')
        price,qty=num(o['price']),num(o['leavesQty'])
        if min(price,qty)<=0:raise ValueError('The price and balance of the order have not been confirmed.')
        entries.append((price,qty))
    prices=[mark]+[p for p,_ in entries]
    if stress_mark is not None:
        prices.append(num(stress_mark))
    adverse_mark=min(prices) if direction==1 else max(prices)
    limit=adverse_mark*(1-direction*target)
    size=q+sum((v for _,v in entries),ZERO)
    cost=q*avg+sum((p*v for p,v in entries),ZERO)
    opening=sum((p*v*taker for p,v in entries),ZERO)
    brackets=projection_brackets(risk,size*max(prices+[avg] if direction==1 else prices+[avg,limit]))
    rate,deduction=tier(brackets,size*limit)
    # At the adverse limit, each same-direction fill increases required collateral.
    required=direction*(cost-size*limit)+max(ZERO,size*limit*rate-deduction)+opening+size*limit*taker+size*tick
    reserve=q*avg/leverage+sum((p*v/leverage for p,v in entries),ZERO)+opening+size*adverse_mark*taker+size*tick
    keep=max(required,reserve)
    factor=max(Decimal(1),num(risk.get('marginMultiplier','1')),reduction_multiplier(risk['exchange'],taker,direction))
    amount=(max(ZERO,wallet-keep)/factor).quantize(Decimal('.0001'),rounding=ROUND_DOWN)
    cap_proof=None
    if native_cap is not None:
        # Verified Demo manual return only: an ADDITIONAL maximum, min() never raises the amount.
        bound,closing,ticks=native_bound(native_cap,size,adverse_mark,taker,tick,factor)
        cap_proof=dict(nativeRemovableUsdt=str(num(native_cap)),closingFeeReserveUsdt=str(closing),
                       tickReserveUsdt=str(ticks),factor=str(factor),boundUsdt=str(bound),
                       uncappedAmountUsdt=str(amount),binding=bound<amount)
        amount=min(amount,bound)
    after=wallet-amount*factor
    projected=liquidation(size,cost,after-opening,brackets,direction=direction)
    current=liquidation(q,q*avg,after,risk['currentBrackets'],direction=direction)
    distance=lambda price: direction*(adverse_mark-price)/adverse_mark*100
    projected_distance=distance(projected)
    result=dict(amountUsdt=str(amount),collateralBefore=str(wallet),collateralAfter=str(after),
        targetPct=str(pct),adverseMark=str(adverse_mark),entryOrderCount=len(entries),entryOrderQuantity=str(size-q),
        positionSide='LONG' if direction==1 else 'SHORT',
        positionQuantity=str(q),projectedQuantity=str(size),liquidationNow=str(liq),
        liquidationAfter=str(current),projectedLiquidation=str(projected),
        projectedDistancePct=str(projected_distance),reserveUsdt=str(reserve),
        requiredCollateralUsdt=str(keep),collateralDeficitUsdt=str(max(ZERO,keep-wallet)),
        distanceWithCurrentCollateralPct=str(distance(liquidation(size,cost,wallet-opening,brackets,direction=direction))),
        risk=risk,tick=str(tick),taker=str(taker),inventory=inventory(position,orders))
    if direction==1:
        result.update(lowestMark=str(adverse_mark),buyCount=len(entries),buyQuantity=str(size-q),
                      liquidationAfterBuys=str(projected),distanceAfterBuysPct=str(projected_distance))
    if cap_proof is not None:
        result['manualReturnCap']=cap_proof
    return result


def snapshot(database,client,symbol,*,target_pct='3',manual=None,fee=None):
    from .grid_flexible_cash import margin_mode
    manual=_manual(manual,client)
    if fee is not None and (manual is not None or symbol.get('neutral_run_id')):
        raise ValueError('fee not confirmed.')  # order-price fee reuse is ordinary LONG only, never a return
    if margin_mode(client,symbol['symbol'])!='ISOLATED_MARGIN':raise ValueError('Margin return is available in Isolated mode only.')
    neutral = bool(symbol.get('neutral_run_id'))
    working = neutral and symbol.get('status') == 'RUNNING'
    if working:
        manual=None  # working Neutral stays ANALYSIS-only: no manual cash cap, no new fee path
    read = neutral_inventory if neutral else ordinary_inventory
    p,rows=read(database,client,symbol)
    instruments=[i for i in client.instrument_info(symbol['symbol'])['list'] if i.get('symbol')==symbol['symbol']]
    if len(instruments)!=1:raise ValueError('The exchange has not confirmed the instrument parameters.')
    instrument=instruments[0]
    fee_proof=None
    if manual is not None and client.exchange=='BYBIT':
        fee=demo_return_fee(client,symbol['symbol'],manual)
        saved=num(symbol['taker_fee_rate'])
        evidenced=num(fee['takerFeeRate'])
        taker=max(evidenced,saved)
        fee_proof=dict(policy='EXISTING_DEMO_FEE_POLICY_2026_11_27',source=str(fee.get('source')),
                       sourceSymbol=str(fee.get('sourceSymbol') or ''),roleSources=fee.get('roleSources'),
                       observedAt=fee.get('observedAt'),evidence=fee.get('evidence'),
                       evidencedTakerFeeRate=str(evidenced),savedTakerFeeRate=str(saved),
                       appliedTakerFeeRate=str(taker),basis='MAX(EVIDENCED,SAVED_PLAN)')
    elif fee is not None:
        taker=_verified_taker(fee,client,symbol)  # provenance is recorded by the order-price proof
    else:
        try:
            fees=client.fee_rate(symbol['symbol'])['list']
        except BybitError as exc:
            if working:
                raise ValueError('The exchange has not confirmed the current fee for calculating the reversal risk.') from exc
            raise
        rates=[num(f['takerFeeRate']) for f in fees if f.get('symbol')==symbol['symbol']]
        if len(rates)!=1:raise ValueError('fee not confirmed.')
        taker=max(rates[0],num(symbol['taker_fee_rate']))
    risk=risk_facts(client,symbol['symbol'],p,instrument,taker)
    capacity=manual_return_capacity(client.exchange,p) if manual is not None else None
    if working:
        result = working_return_analysis(database,client,symbol,p,instrument,risk,rows,taker,target_pct)
    else:
        result=calculate(p,instrument,risk,rows,taker,target_pct=target_pct,
                         native_cap=None if capacity is None else capacity['removableUsdt'])
    fresh,latest=read(database,client,symbol)
    from .exchange.grid_margin import stable
    direction=position_direction(p['side'])
    if (not stable(fresh,risk) or inventory(fresh,latest)!=result['inventory'] or
            direction*(num(fresh['markPrice'])-num(result['adverseMark']))<0):
        raise ValueError(STALE)
    if capacity is not None:
        # Same static inventory is not enough: re-read the native capacity and refuse if it no longer
        # admits the amount. This is one more snapshot, not a promise about future prices.
        again=manual_return_capacity(client.exchange,fresh)
        cap=result['manualReturnCap']
        bound,_,_=native_bound(again['removableUsdt'],num(result['projectedQuantity']),num(result['adverseMark']),
                               num(result['taker']),num(result['tick']),num(cap['factor']))
        if bound<num(result['amountUsdt']):
            raise ValueError(STALE)
        result['manualReturnCap']={**cap,'native':capacity,'freshNative':again,'freshBoundUsdt':str(bound),
                                   'context':'VERIFIED_DEMO_MANUAL_RETURN'}
    if fee_proof is not None:
        result['feeEvidence']=fee_proof
    if working and (working_orders_key(latest) != working_orders_key(rows) or not
            num(result['reversalAnalysis']['lowerMark']) <= num(fresh['markPrice']) <= num(result['reversalAnalysis']['upperMark'])):
        raise ValueError('Orders or Mark changed during the reversal calculation. Calculate again.')
    result['quotedAtMs']=int(time.time()*1000)
    return result


def ordinary_inventory(database,client,symbol):
    side=symbol.get('position_side','Buy')
    p=next((p for p in client.position(symbol['symbol'])['list'] if p['symbol']==symbol['symbol'] and num(p['size'])>0),None)
    if not p:raise ValueError('There is no open position.')
    if p.get('side')!=side:raise ValueError('The side of the position diverges from the direction of the Grid.')
    rows=client.open_orders_for_symbol(symbol['symbol'])['list']
    # An unresolved local BUY may have filled or be about to be sent. Never omit it.
    with database.connect() as c:
        local=c.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s
          AND cycle_number=%s AND side=%s AND status IN
          ('SUBMITTED','NEW','PARTIALLY_FILLED','WAITING_POST_ONLY','SUBMISSION_UNCERTAIN',
           'CANCEL_REQUESTED','BUY_TRAIL_CANCEL_REQUESTED','RESEED_PLANNED')""",
          (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],side)).fetchall()
    native={str(o['orderId']):o for o in rows if o['side']==side}
    if symbol.get('_ladder_repair'):
        # Ladder repair runs under the run lock and sends nothing meanwhile, so cells that wait
        # unsent (the lost one, frozen ones) cannot fill; their own admission (budget, 3%) runs when they are placed.
        local=[o for o in local if not (o['status']=='WAITING_POST_ONLY' and not o.get('exchange_order_id'))]
    for o in local:
        n=native.get(str(o.get('exchange_order_id')))
        if not n or n.get('orderLinkId')!=o['order_link_id']:
            raise ValueError('The order to increase the position changes. Wait for reconciliation and calculate again.')
    if set(native)!={str(o['exchange_order_id']) for o in local}:
        raise ValueError('There is a request to increase a position outside the confirmed grid journal.')
    return p,rows


def neutral_inventory(database,client,symbol):
    from .grid_neutral import TERMINAL, native_position, order_fact
    working = symbol.get('status') == 'RUNNING'
    expected_status = 'RUNNING' if working else 'POSITION_ONLY'
    with database.connect() as db:
        run=db.execute('SELECT status,plan FROM neutral_grid_runs WHERE id=%s', (symbol['neutral_run_id'],)).fetchone()
        if not run or run['status']!=expected_status:
            raise ValueError('To return the neutral grid margin, first leave only the position.')
        orders=db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s',
                          (symbol['neutral_run_id'],)).fetchall()
    rows=client.neutral_open_orders(symbol['symbol'])['list']
    p,qty=native_position(client,symbol['symbol'])
    expected=sum((position_direction(o['side'])*o['executed_quantity'] for o in orders),ZERO)
    active = [order for order in orders if order['status'] not in TERMINAL]
    if not working and (rows or active or qty==0 or qty!=expected):
        raise ValueError('The exchange has not confirmed a retained position with no active orders.')
    if working:
        if qty == 0 or qty != expected:
            raise ValueError('For calculation, you need a verified open position of the neutral grid.')
        if len(rows) != len(active) or any(o['status']!='OPEN' or o['kind']!='CELL' or not o['exchange_order_id'] for o in active):
            raise ValueError('We are waiting for exact confirmation of all BUY and SELL of the neutral grid.')
        if len({str(row.get('orderId')) for row in rows}) != len(rows):
            raise ValueError('The exchange returned ambiguous orders to the neutral grid.')
        for order in active:
            native = order_fact(dict(order,symbol=symbol['symbol']),rows,run['plan'])
            if (not native or native['orderStatus'] not in {'New','PartiallyFilled'}
                    or num(native['cumExecQty']) != order['executed_quantity']
                    or native.get('leavesQty') in (None,'')
                    or num(native.get('leavesQty')) != order['quantity']-order['executed_quantity']
                    or num(native['leavesQty'])<=ZERO):
                raise ValueError('The execution or balance of the order has changed. Wait for the grid to be verified.')
    return p,rows


def working_orders_key(orders):
    return sorted((str(order['orderId']), order['orderLinkId'], order['side'], num(order['price']),
                   num(order['cumExecQty']), num(order['leavesQty'])) for order in orders)


def working_return_analysis(database,client,symbol,position,instrument,risk,orders,taker,target_pct):
    from .grid_margin_reversal import reversal_analysis
    from .grid_neutral_portfolio import spendable
    from .multi_grid import _free_usdt
    if not MINIMUM_TARGET <= num(target_pct) <= 100:
        raise ValueError('Distance to liquidation must be from 3% to 100%.')
    client._neutral_portfolio_reader = True
    available = spendable(database,symbol['exchange_connection_id'],
                          _free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),ordinary=True,client=client) if orders else None
    analysis = reversal_analysis(position,instrument,risk,orders,taker,target_pct,available)
    stress = analysis['lowerMark'] if position['side']=='Buy' else analysis['upperMark']
    result = calculate(position,instrument,risk,orders,taker,target_pct=target_pct,stress_mark=stress)
    modeled = result['amountUsdt'] if analysis['meetsTarget'] and Decimal(result['projectedDistancePct'])>=num(target_pct) else '0'
    return {**result,'amountUsdt':'0','modeledReturnUsdt':modeled,'analysisOnly':True,'reversalAnalysis':analysis}


def view(row):
    return dict(returnId=str(row['id']),status=row['status'],message=row['message'],
                createdAt=row.get('created_at').isoformat() if row.get('created_at') else None,
                updatedAt=row.get('updated_at').isoformat() if row.get('updated_at') else None,**row['proof'])


def quote(database,client,symbol,*,target_pct='3',manual=None):
    proof=snapshot(database,client,symbol,target_pct=target_pct,manual=manual)
    if proof.get('analysisOnly'):
        return {**proof,'status':'ANALYSIS'}
    identity=str(uuid.uuid4())
    with database.connect() as c:
        row=c.execute("""INSERT INTO grid_margin_returns(id,run_id,neutral_run_id,symbol,cycle_generation,status,amount_usdt,proof)
          VALUES(%s,%s,%s,%s,%s,'QUOTED',%s,%s) RETURNING *""",
          (identity,symbol.get('run_id'),symbol.get('neutral_run_id'),symbol['symbol'],symbol.get('cycle_generation'),
           proof['amountUsdt'],Jsonb(proof))).fetchone()
    return view(row)


def reconcile(database,client,symbol,row):
    if row['status'] not in PENDING:return view(row)
    from .exchange.grid_margin import confirmed_reduction
    proof=confirmed_reduction(client,symbol['symbol'],row)
    if proof is None:return view(row)
    with database.connect() as c:
        row=c.execute("UPDATE grid_margin_returns SET status='DONE',proof=proof || %s,message='The margin was returned to the balance of the exchange account.',updated_at=now() WHERE id=%s RETURNING *",
                      (Jsonb(dict(confirmedReturn=proof)),row['id'])).fetchone()
    return view(row)


def neutral_return_pending(database,client,run):
    with database.connect() as db:
        row=db.execute("""SELECT * FROM grid_margin_returns WHERE neutral_run_id=%s
                        AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')""",(run['id'],)).fetchone()
    return bool(row and reconcile(database,client,run,row)['status'] in PENDING)


def apply(database,client,symbol,row,*,manual=None):
    if row['status']!='QUOTED':return reconcile(database,client,symbol,row)
    if str(row['cycle_generation'])!=str(symbol.get('cycle_generation')):raise ValueError('The cycle has changed. A new calculation is needed.')
    # Demo: the native cap and fee policy are re-evaluated here; a lower amount refuses before SUBMITTING.
    fresh=snapshot(database,client,symbol,target_pct=row['proof']['targetPct'],manual=manual)
    if fresh['inventory']!=row['proof']['inventory'] or num(fresh['amountUsdt'])<num(row['amount_usdt']) or num(row['amount_usdt'])<=0:
        raise ValueError('The position, orders or available amount changed. A new calculation is required.')
    # Claim once before the native write. A restart/timeout can only reconcile.
    with database.connect() as c:
        row=c.execute("""UPDATE grid_margin_returns mr SET status='SUBMITTING',sent_ms=%s,proof=proof || %s,updated_at=now()
          WHERE mr.id=%s AND mr.status='QUOTED' AND (mr.neutral_run_id IS NULL OR EXISTS (
            SELECT 1 FROM neutral_grid_runs n JOIN exchange_connections a ON a.id=n.exchange_connection_id
            WHERE n.id=mr.neutral_run_id AND n.status='POSITION_ONLY'
            AND (a.trading_mode='DEMO' OR (a.trading_mode='LIVE' AND a.live_trading_enabled AND a.verification_status='ok'))
            FOR SHARE OF n,a)) RETURNING mr.*""",
          (client._clock_ms(),Jsonb(dict(preflight=fresh)),row['id'])).fetchone()
    if not row:raise ValueError('Margin return is already being processed.')
    from .exchange.grid_margin import reduce_collateral
    try:response=reduce_collateral(client,symbol['symbol'],str(row['amount_usdt']))
    except Exception as exc:
        phase='ABORTED' if getattr(exc,'rejected',False) else 'UNCERTAIN'
        with database.connect() as c:
            row=c.execute('UPDATE grid_margin_returns SET status=%s,message=%s,updated_at=now() WHERE id=%s RETURNING *',
               (phase,'Return not confirmed: '+str(exc),row['id'])).fetchone()
        return view(row)
    with database.connect() as c:
        row=c.execute("UPDATE grid_margin_returns SET status='ACCEPTED',response=%s,message='The exchange accepted the return; We check the confirmation.',updated_at=now() WHERE id=%s RETURNING *",
                      (Jsonb(response),row['id'])).fetchone()
    return reconcile(database,client,symbol,row)
