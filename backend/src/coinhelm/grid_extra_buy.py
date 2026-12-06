"""User-approved additional BUYs. No calls on import; native writes only in apply.

Shared isolated, one-way LONG workflow. Exchange risk facts live in the adapter layer.
Unknown writes are read-reconciled, never replayed (including after a crash).
"""
import time
import uuid
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from psycopg.types.json import Jsonb

from .exchange.bybit import BybitError
from .grid_geometry import buy_count
from .grid_position_risk import liquidation, num, tier

ZERO = Decimal(0)
TERMINAL = {'DONE', 'ABORTED'}
BUY_TERMINAL = {'FILLED', 'CANCELLED', 'REJECTED', 'BUY_TRAIL_CANCELLED',
                'POST_ONLY_REPLACED', 'BUY_PAUSE_CANCELLED', 'REENTRY_RETIRED', 'RESEED_ABORTED'}


def ceil(value, increment):
    return (value / increment).to_integral_value(rounding=ROUND_CEILING) * increment


def calculate(symbol, position, instrument, book, available, count, *, prices=None, target=None):
    """Reserve at the lowest Mark, including the zero/partial/full-fill endpoints.

    BUY fill IM is deliberately NOT credited to the projected isolated wallet.
    This conservative reserve cannot depend on an exchange IM transfer timing.
    All fill contributions to required wallet are positive below the lowest BUY;
    bracket boundaries are checked by the native piecewise maintenance formula.
    """
    from .multi_grid import _close_floor
    lifebuoy = symbol.get('_lifebuoy')
    expected_status = 'POSITION_ONLY' if lifebuoy else 'RUNNING'
    if (symbol.get('status') != expected_status or (symbol.get('buy_paused') and not lifebuoy)
            or position.get('side') != 'Buy' or str(position.get('positionIdx')) != '0'
            or position.get('marginMode') != 'ISOLATED_MARGIN'):
        raise ValueError('Extra BUY is available to a running Isolated LONG without a BUY pause.')
    if type(count) is not int or not 1 <= count <= buy_count(symbol):
        raise ValueError('The number must be from 1 to the number of BUY slots of the current grid.')
    if lifebuoy and count != 1:
        raise ValueError('The lifebuoy allows only one working pair.')
    q, avg, mark, native_liq = (num(position[k]) for k in
        ('size', 'avgPrice', 'markPrice', 'liqPrice'))
    risk=position.get('_extra_margin_risk') or dict(exchange='BINANCE',collateral=position['isolatedWallet'],
        marginMultiplier='1',balance=position['isolatedWallet'],balanceLabel='Isolated wallet',
        brackets=instrument['leverageBrackets'],currentBrackets=instrument['leverageBrackets'])
    wallet=num(risk['collateral']);multiplier=num(risk['marginMultiplier'])
    qty, leverage, maker, taker = (num(symbol[k]) for k in
        ('quantity_per_cell', 'leverage', 'maker_fee_rate', 'taker_fee_rate'))
    tick = num(instrument['priceFilter']['tickSize'])
    lot = instrument['lotSizeFilter']
    qty_step = num(lot['qtyStep'])
    step = num(symbol['extra_buy_step'])
    bid, ask = num(book['b'][0][0]), num(book['a'][0][0])
    if (min(q,avg,mark,qty,leverage,tick,qty_step,step) <= 0
            or (native_liq == 0 and target is None)
            or not 0 < bid < ask or native_liq >= mark
            or num(position['leverage']) != leverage or qty % qty_step
            or qty < num(lot['minOrderQty']) or qty > num(lot['maxOrderQty'])):
        raise ValueError('Price, volume, leverage or exchange filters are not confirmed.')
    distance = (mark-native_liq)/mark
    if distance < Decimal('.03'):
        raise ValueError('First, restore the buffer before liquidation: it is now less than 3%.')
    reuse_existing = lifebuoy and lifebuoy.get('useExistingMargin') is True
    target = (Decimal('.03') if reuse_existing else distance) if target is None else num(target)
    if reuse_existing and target not in (Decimal('.03'), Decimal('.06')):  # .06: quotes frozen before
        raise ValueError('Using existing margin requires an estimated headroom of 3%.')
    if not Decimal('.03') <= target < 1:
        raise ValueError('The fixed distance-to-liquidation percentage is invalid.')
    brackets = risk['brackets']
    modeled = liquidation(q, q*avg, wallet, risk['currentBrackets'])
    if abs(modeled-native_liq) > tick:
        raise ValueError('The calculated liquidation price differs from the exchange value; the additional buy is blocked.')
    explicit_prices = lifebuoy and 'buyPrice' in lifebuoy
    if explicit_prices:
        selected_buy = num(lifebuoy['buyPrice'])
        if prices is not None and list(map(num,prices)) != [selected_buy]:
            raise ValueError('The purchase price differs from the confirmed pair setting.')
        prices = [selected_buy]
    if prices is None:
        anchor = min(mark,bid,avg)
        prices = [((anchor-step*(i+1))/tick).to_integral_value(rounding=ROUND_FLOOR)*tick for i in range(count)]
    prices = [num(p) for p in prices]
    if (len(prices) != count or len(set(prices)) != count
            or any(p<=0 or p>=min(mark,bid,avg) or p%tick for p in prices)
            or any(a-b < step for a,b in zip(prices,prices[1:]))
            or any(qty*p<num(lot['minNotionalValue']) for p in prices)):
        raise ValueError('BUY must be below the market and average, with the saved step and filters.')
    peer_buys = symbol.get('_lifebuoy_peer_buys',[])
    if any(num(v['price'])>=min(mark,bid) or num(v['remainingQuantity'])<=0 for v in peer_buys):
        raise ValueError('The pending BUY has reached the market or its balance has changed; wait for verification first.')
    own_lowest = prices[-1]
    lowest = min(prices+[num(v['price']) for v in peer_buys])
    # Already acquired recovery lots are in native size/collateral. Never credit
    # future SELL profit or released margin. Prove their exits cannot worsen the
    # lower-BUY projection after conservative closing fees.
    for peer in symbol.get('_lifebuoy_peer_sells',[]):
        if num(peer['price'])*(1-taker*multiplier)<lowest+tick:
            raise ValueError('The previous SELL is too low relative to the new BUY; wait for it to be completed.')
    if explicit_prices:
        selected_sell = num(lifebuoy['sellPrice'])
        if selected_sell <= own_lowest or selected_sell % tick:
            raise ValueError('The sale price must be higher than the purchase price and correspond to the exchange price step.')
        sell_floor = ceil(_close_floor(own_lowest,qty,num(symbol['min_net_profit_usdt']),taker,maker),tick)
        if selected_sell < sell_floor:
            raise ValueError(f'The sale price does not cover fees and the minimum NET. Acceptable is not lower than {sell_floor} USDT. Enter a different price or change parameters.')
    if num(position.get('stopLoss') or 0) >= lowest:
        raise ValueError('The lower BUY crosses the current Stop Loss.')
    threshold = num(symbol.get('extra_buy_downside_threshold') or 0)
    if threshold and lowest <= threshold:
        raise ValueError('The lower BUY crosses the protection below the grid. Its parameters do not change automatically.')
    pending_qty=sum((num(v['remainingQuantity']) for v in peer_buys),ZERO)
    pending_cost=sum((num(v['remainingQuantity'])*num(v['price']) for v in peer_buys),ZERO)
    final_q = q+qty*count+pending_qty
    # Validate the leverage cap against the largest modeled notional, too.
    max_notional = final_q*max([mark,avg,num(symbol['take_profit_price'])]+[num(v['price']) for v in peer_buys])
    tier(brackets,max_notional)
    b = next(b for b in brackets if num(b['notionalFloor'])<=max_notional<num(b['notionalCap']))
    if leverage > num(b['initialLeverage']):
        raise ValueError('The selected leverage exceeds the exchange limit for the new position size.')
    from .exchange.grid_margin import projection_brackets
    brackets=projection_brackets(risk,max_notional)
    limit = lowest*(1-target)
    # All pending BUY contributions to required collateral are positive below
    # the lowest BUY. Reserving all peer remainders therefore bounds every subset
    # and fill order without credit for future entry IM, sales or funding.
    stages, cost, size, fees = [], q*avg+pending_cost, q+pending_qty, pending_cost*taker
    # One tick of wallet protection covers the native liquidation rounding
    # tolerance. Opening/closing fees use the saved conservative taker rate.
    required = ZERO
    for i in range(count+1):
        if i:
            cost += qty*prices[i-1]; size += qty; fees += qty*prices[i-1]*taker
        rate,deduction = tier(brackets,size*limit)
        need = cost-size*limit+max(ZERO,size*limit*rate-deduction)+fees*multiplier+size*limit*taker*multiplier+size*tick
        required = max(required,need-wallet)
        average = cost/size
        basis = own_lowest if lifebuoy else average
        sell = selected_sell if explicit_prices else ceil(max(basis+step,_close_floor(basis,qty,num(symbol['min_net_profit_usdt']),taker,maker)),tick)
        if sell >= num(symbol['take_profit_price']):
            raise ValueError('Before a separate TP there is no room for a regular SELL with the current NET floor.')
        stages.append(dict(filled=i, quantity=str(size), average=str(average), firstSell=str(sell),
                           cost=str(cost), openingFees=str(fees)))
    margin = ceil(max(ZERO,required)/multiplier,Decimal('.0001'))
    buy_reserve = ceil(sum((qty*p for p in prices),ZERO)/leverage,Decimal('.0001'))
    fee_reserve = ceil((pending_cost+sum((qty*p for p in prices),ZERO)+final_q*max(mark,avg,num(symbol['take_profit_price'])))*taker,Decimal('.0001'))
    total = margin+buy_reserve+fee_reserve
    for s in stages:
        liq=liquidation(num(s['quantity']),num(s['cost']),wallet+margin*multiplier-num(s['openingFees'])*multiplier,brackets)
        s.update(liquidation=str(liq), distancePct=str((lowest-liq)/lowest*100))
    return dict(**({'lifebuoy': lifebuoy} if lifebuoy else {}),
                count=count, prices=list(map(str,prices)), quantityPerBuy=str(qty), step=str(step),
                targetDistancePct=str(target*100), mark=str(mark), average=str(avg), size=str(q),
                currentLiquidation=str(native_liq), marginBalance=str(risk['balance']), marginBalanceLabel=risk['balanceLabel'],
                risk=risk, tick=str(tick), lowestPrice=str(lowest),
                marginUsdt=str(margin), buyReserveUsdt=str(buy_reserve), feeReserveUsdt=str(fee_reserve),
                totalUsdt=str(total), availableUsdt=str(num(available)), remainingUsdt=str(num(available)-total),
                affordable=total<=num(available), stages=stages,
                cycleGeneration=str(symbol['cycle_generation']), symbol=symbol['symbol'])


def scope(symbol):
    return symbol['run_id'],symbol['symbol'],symbol['cycle_number']


FEE_UNCONFIRMED='The exchange has not confirmed the current account fees.'
DEMO_FEE_POLICY='EXISTING_DEMO_FEE_POLICY_2026_11_27'
DEMO_CASH_POLICY='EXISTING_SHARED_STRATEGY_RESERVATIONS'
DEMO_EXCHANGES=('BINANCE','BYBIT')
# Keys that CoinHelm wrappers (grid_neutral_portfolio.bind_wallet, multi_grid) inject into a wallet
# dict. They are internal reservations, never native wallet fields; the verified Demo cash path drops
# them from its local copy so the shared reservation set is subtracted exactly once.
COINHELM_WALLET_RESERVE_KEYS=('coinhelmStrategyReserveUsdt','coinhelmNeutralReserveUsdt')


def verified_demo_account(database, client, symbol):
    """database-verified BINANCE or BYBIT Demo account of the run, or None (legacy).

    Only a client explicitly bound (fee_evidence.bind_fee_store) to a BINANCE/BYBIT DEMO account is
    considered. Live, other-exchange and unbound clients return None with NO query, so their path is
    the exact legacy path. Payload, saved quote JSON, symbol rows and client base URLs are never
    consulted. The bound Demo is re-verified against the database: the run's own account must be the
    bound account, run and account belong to the same user, run AND account are DEMO, and the exchange
    is identical on store, client, account and run. Any contradiction refuses before any fee or cash
    read and before any native write.
    """
    store=getattr(client,'_coinhelm_fee_store',None)
    if (not isinstance(store,tuple) or len(store)!=4 or store[2] not in DEMO_EXCHANGES
            or store[3]!='DEMO'):
        return None
    exchange=store[2]
    if getattr(client,'exchange',None)!=exchange:
        raise ValueError(FEE_UNCONFIRMED)
    with database.connect() as db:
        account=db.execute('''SELECT a.id,a.exchange,a.trading_mode,a.user_id AS account_user_id,
            r.trading_mode AS run_mode,r.exchange AS run_exchange,r.user_id AS run_user_id,
            r.exchange_connection_id FROM grid_runs r JOIN exchange_connections a ON a.id=r.exchange_connection_id
            WHERE r.id=%s''',(symbol['run_id'],)).fetchone()
    if (not account or str(account['id'])!=str(store[1]) or str(account['exchange_connection_id'])!=str(store[1])
            or account['exchange']!=exchange or account['run_exchange']!=exchange
            or account['trading_mode']!='DEMO' or account['run_mode']!='DEMO'
            or account['run_user_id'] is None or str(account['run_user_id'])!=str(account['account_user_id'])):
        raise ValueError(FEE_UNCONFIRMED)
    return dict(id=str(account['id']),exchange=exchange,trading_mode='DEMO')


def verified_bybit_demo_fee_account(database, client, symbol):
    """ compatibility: the Bybit Demo fee context (lifebuoy SELL step), or None (legacy).

    Unchanged contract: only a BYBIT DEMO bound store enters; Binance, Live and unbound clients
    return None with no query (Binance fees stay the native fee_rate read). Verification is the
    shared `verified_demo_account`.
    """
    store=getattr(client,'_coinhelm_fee_store',None)
    if not isinstance(store,tuple) or len(store)!=4 or store[2]!='BYBIT' or store[3]!='DEMO':
        return None
    return verified_demo_account(database,client,symbol)


def demo_cash(database, client, symbol, account):
    """spendable USDT for a verified Demo ExtraBUY/lifebuoy check.

    One fresh native wallet read. Only the CoinHelm-injected reserve keys are dropped from a LOCAL
    copy (every native field is kept and nothing is mutated), so the existing `available_usdt` yields
    the native free USDT. The existing `grid_neutral_portfolio.manual_margin_funds` then subtracts
    the existing shared reservation set once (other coins/runs, SHORT/Neutral, Calculator and
    in-flight transfers; this coin of this run excluded; unknown native commitment keeps the full
    budget). No arithmetic is duplicated here and nothing is loaned or anticipated.
    """
    from .grid_flexible_cash import available_usdt
    from .grid_neutral_portfolio import manual_margin_funds
    wallet=client.wallet_balance()
    if not isinstance(wallet,dict):
        raise ValueError('The exchange has not confirmed free USDT.')
    stripped=sorted(k for k in COINHELM_WALLET_RESERVE_KEYS if k in wallet)
    native_wallet={k:v for k,v in wallet.items() if k not in COINHELM_WALLET_RESERVE_KEYS}
    native=available_usdt(client,native_wallet)
    funds=manual_margin_funds(database,account['id'],symbol['run_id'],symbol['symbol'],native,client=client)
    proof=dict(policy=DEMO_CASH_POLICY,context='VERIFIED_DEMO_EXTRA_BUY_CASH',
               exchange=account['exchange'],tradingMode='DEMO',
               nativeAvailableUsdt=str(funds['nativeAvailableUsdt']),reservedUsdt=str(funds['reservedUsdt']),
               availableUsdt=str(funds['availableUsdt']),
               nativeSource='FRESH_EXCHANGE_WALLET_READ',
               reservedSource='COINHELM_SHARED_STRATEGY_RESERVATIONS',reservedIsNativeWalletField=False,
               ownCoinExcluded=True,ignoredWrapperKeys=stripped,
               observedAtMs=int(time.time()*1000),authorizesTrading=False)
    return funds['availableUsdt'],proof


def demo_fee_facts(database, client, symbol, account, *, context='VERIFIED_BYBIT_DEMO_EXTRA_BUY'):
    """Existing approved Demo fee policy (require_fee), per role max(evidenced, saved plan).

    `context` only labels the provenance record (ExtraBUY snapshot or lifebuoy SELL step);
    it never changes sourcing, selection or math.
    """
    from .exchange.fee_evidence import bind_fee_store, require_fee
    if '_coinhelm_fee_store' not in vars(client):
        # A delegating read wrapper (lifebuoy) sees the bound store but require_fee reads
        # vars(): bind the SAME database-verified account onto it, nothing else.
        bind_fee_store(client,database,account)
    fee=require_fee(client,symbol['symbol'],'DEMO')  # native first; rate limits propagate
    if fee.get('symbol')!=symbol['symbol']:
        raise ValueError(FEE_UNCONFIRMED)
    roles={}
    for role in ('maker','taker'):
        saved=num(symbol[role+'_fee_rate']);evidenced=num(fee[role+'FeeRate'])
        roles[role]=dict(saved=saved,evidenced=evidenced,applied=max(evidenced,saved))
    role_sources=fee.get('roleSources') or {role:str(fee.get('source')) for role in roles}
    proof=dict(policy=DEMO_FEE_POLICY,context=context,
               source=str(fee.get('source')),sourceSymbol=str(fee.get('sourceSymbol') or ''),
               roleSources=role_sources,defaultUsed=any(v=='DEMO_DEFAULT' for v in role_sources.values()),
               observedAt=fee.get('observedAt'),evidence=fee.get('evidence'),basis='MAX(EVIDENCED,SAVED_PLAN)')
    for role,v in roles.items():
        name=role.capitalize()
        proof.update({f'evidenced{name}FeeRate':str(v['evidenced']),f'saved{name}FeeRate':str(v['saved']),
                      f'applied{name}FeeRate':str(v['applied'])})
    return roles['maker']['applied'],roles['taker']['applied'],proof


def snapshot(database, client, symbol, count, *, prices=None, target=None, own_batch=None):
    if getattr(client,'exchange','') not in {'BINANCE','BYBIT'}:
        raise ValueError('The exchange is not supported by the Grid adapter.')
    # Legacy (Live/unbound) clients: None with no query. A contradicted Demo scope refuses here,
    # before any exchange read, fee read, cash read or write.
    demo_account=verified_demo_account(database,client,symbol)
    client.account_info()
    peers=[]
    if symbol.get('_lifebuoy'):
        from .grid_lifebuoy import portfolio
        peers=portfolio(database,client,symbol,admission=True)
        symbol=dict(symbol,_lifebuoy_peer_sells=[p for p in peers if p.get('side','Sell')=='Sell'],
                    _lifebuoy_peer_buys=[p for p in peers if p.get('side')=='Buy'])
    with database.connect() as db:
        orders=db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',scope(symbol)).fetchall()
        levels=db.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s',scope(symbol)[:2]).fetchall()
    peer_buys={str(p['exchange_order_id']):p for p in peers if p.get('side')=='Buy'}
    if any(o['side']=='Buy' and o['status'] not in BUY_TERMINAL
           and not (str(o.get('exchange_order_id')) in peer_buys and o['status'] in {'NEW','SUBMITTED','PARTIALLY_FILLED'})
           and (own_batch is None or str(o.get('extra_buy_batch_id'))!=str(own_batch)) for o in orders):
        raise ValueError('There are BUY intentions, a pause or unconfirmed purchases. First, wait for them to complete.')
    native=client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(native,list):
        raise ValueError('The list of exchange orders has not been confirmed.')
    native_buys=[o for o in native if o.get('side')=='Buy']
    if len(native_buys)!=len(peer_buys) or {str(o.get('orderId')) for o in native_buys}!=set(peer_buys):
        raise ValueError('BUY orders remain on the exchange outside of confirmed Lifebuoy pairs.')
    for fact in native_buys:
        peer=peer_buys[str(fact['orderId'])]
        if (fact.get('orderLinkId')!=peer['order_link_id'] or fact.get('reduceOnly') is not False
                or fact.get('timeInForce') not in {'GTX','PostOnly'}
                or fact.get('orderStatus') not in {'New','PartiallyFilled'}
                or num(fact.get('qty'))!=num(peer['quantity'])
                or num(fact.get('cumExecQty'))!=num(peer['filledQuantity'])
                or num(fact.get('price'))!=num(peer['price'])):
            raise ValueError('The pending BUY has changed; a new reconciliation is required.')
    if symbol.get('_lifebuoy'):
        from .grid_downside_protection import grid_open_orders
        grid_open_orders(client, symbol, peers)
    if len(levels)!=int(symbol['grid_count'])+1:
        raise ValueError('There is no complete geometry of the current grid.')
    values=sorted(num(row['price']) for row in levels)
    step=min(b-a for a,b in zip(values,values[1:]))
    recovery=symbol.get('_lifebuoy')
    recovery_step=(num(recovery['sellPrice'])-num(recovery['buyPrice']) if 'buyPrice' in recovery else num(recovery['step'])) if recovery else step
    symbol=dict(symbol,extra_buy_step=recovery_step)
    fee_proof=None
    # Fee sourcing: only Bybit Demo uses the existing Demo fee policy; Binance (Demo or Live), Bybit
    # Live and unbound clients keep the native fee_rate read.
    if demo_account is None or demo_account['exchange']!='BYBIT':
        fees=client.fee_rate(symbol['symbol']).get('list') or []
        fee=next((f for f in fees if f.get('symbol')==symbol['symbol']),None)
        if not fee:
            raise ValueError(FEE_UNCONFIRMED)
        symbol['maker_fee_rate']=max(num(symbol['maker_fee_rate']),num(fee['makerFeeRate']))
        symbol['taker_fee_rate']=max(num(symbol['taker_fee_rate']),num(fee['takerFeeRate']))
    else:
        symbol['maker_fee_rate'],symbol['taker_fee_rate'],fee_proof=demo_fee_facts(database,client,symbol,demo_account)
    if symbol.get('downside_protection_enabled') and not symbol.get('_lifebuoy'):
        from .grid_downside_protection import trigger_price
        symbol['extra_buy_downside_threshold']=trigger_price(symbol,levels)
    positions=client.position(symbol['symbol']).get('list') or []
    position=next((p for p in positions if p['symbol']==symbol['symbol'] and num(p['size'])>0),None)
    if not position:
        raise ValueError('There is no confirmed open position.')
    if symbol.get('_lifebuoy') and (
            num(position.get('takeProfit') or 0) != num(symbol.get('take_profit_price') or 0)
            or num(position.get('stopLoss') or 0) != num(symbol.get('stop_loss_price') or 0)
            or num(symbol.get('take_profit_price') or 0) <= 0):
        raise ValueError('Saved TP/SL positions are not confirmed by the exchange. First restore protection.')
    instruments=client.instrument_info(symbol['symbol']).get('list') or []
    instrument=next((i for i in instruments if i['symbol']==symbol['symbol']),None)
    if not instrument:
        raise ValueError('Exchange filters are not confirmed.')
    from .exchange.grid_margin import risk_facts, stable
    from .grid_flexible_cash import available_usdt, margin_mode
    risk=risk_facts(client,symbol['symbol'],position,instrument,num(symbol['taker_fee_rate']))
    normalized=dict(position,marginMode=margin_mode(client,symbol['symbol']),_extra_margin_risk=risk)
    cash_proof=None
    if demo_account is None:
        # Legacy Live/unbound: the exact prior single expression, so the native read order stays
        # orderbook BEFORE wallet (available_usdt) as in the committed calculate call.
        result=calculate(symbol,normalized,instrument,client.orderbook(symbol['symbol']),available_usdt(client),count,prices=prices,target=target)
    else:
        available,cash_proof=demo_cash(database,client,symbol,demo_account)
        result=calculate(symbol,normalized,instrument,client.orderbook(symbol['symbol']),available,count,prices=prices,target=target)
    final=next((p for p in client.position(symbol['symbol']).get('list',[]) if p['symbol']==symbol['symbol']),{})
    if not stable(final,risk):
        raise ValueError('The position changed during calculation. Update your calculator.')
    if symbol.get('_lifebuoy'):
        result['parallelPairs']=peers
    if fee_proof is not None:
        result['feeEvidence']=fee_proof  # verified Bybit Demo only; legacy quotes stay key-for-key unchanged
    if cash_proof is not None:
        result['cashEvidence']=cash_proof  # verified Binance/Bybit Demo only; persisted with the quote
    return result


def save_state(database, batch_id, status, message='', **fields):
    allowed={'margin_sent_ms','margin_confirmed','quote','margin_response'}
    if not set(fields)<=allowed:
        raise ValueError('Invalid journal fields')
    updates=['status=%s','message=%s','updated_at=now()']+[f'{k}=%s' for k in fields]
    values=[status,message]+[Jsonb(v) if k in {'quote','margin_response'} else v for k,v in fields.items()]+[batch_id]
    with database.connect() as db:
        db.execute('UPDATE grid_extra_buy_batches SET '+','.join(updates)+' WHERE id=%s',values)
        if status=='PREPARED':
            db.execute('''UPDATE grid_run_symbols s SET extra_buy_pending_id=x.id
                FROM grid_extra_buy_batches x WHERE x.id=%s AND s.run_id=x.run_id
                AND s.symbol=x.symbol AND s.cycle_generation=x.cycle_generation''',(batch_id,))
        elif status in TERMINAL:
            db.execute('UPDATE grid_run_symbols SET extra_buy_pending_id=NULL WHERE extra_buy_pending_id=%s',(batch_id,))


def view(batch):
    return dict(batchId=str(batch['id']),status=batch['status'],message=batch['message'],quote=batch['quote'])


def get_batch(database, batch_id, run_id):
    with database.connect() as db:
        result=db.execute('SELECT * FROM grid_extra_buy_batches WHERE id=%s AND run_id=%s',(batch_id,run_id)).fetchone()
    if not result:
        raise ValueError('The calculation was not found on the selected account and in the current session.')
    return result


def create_quote(database, client, symbol, count):
    result=snapshot(database,client,symbol,count)
    identity=str(uuid.uuid4())
    with database.connect() as db:
        db.execute('''INSERT INTO grid_extra_buy_batches
            (id,run_id,symbol,cycle_number,cycle_generation,status,quote)
            VALUES (%s,%s,%s,%s,%s,'QUOTED',%s)''',
            (identity,*scope(symbol),symbol['cycle_generation'],Jsonb(result)))
    return view(get_batch(database,identity,symbol['run_id']))


def confirm_margin(database, client, symbol, batch):
    from .exchange.grid_margin import confirmed_addition
    return confirmed_addition(client,symbol['symbol'],batch)


def apply(database, client, symbol, batch_id, *, assert_live):
    """Caller owns the run lock. Each external send follows a committed journal.

    No retry path sends anything. Client-approved prices and cash ceilings are
    immutable; target distance is freshly frozen at Apply, not at popup opening.
    """
    from .grid_operations import require_grid_idle
    batch=get_batch(database,batch_id,symbol['run_id'])
    if batch['status']!='QUOTED':
        return view(batch)
    if (batch['symbol']!=symbol['symbol'] or batch['cycle_number']!=symbol['cycle_number']
            or str(batch['cycle_generation'])!=str(symbol['cycle_generation'])):
        raise ValueError('The cycle has changed. Open a new calculation.')
    with database.connect() as db:
        run=db.execute('SELECT * FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        commands=db.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND status IN ('PENDING','PROCESSING') LIMIT 1",(symbol['run_id'],)).fetchone()
    if not run or run['status']!='RUNNING':
        raise ValueError('The session is already stopping or has not yet started.')
    if commands:
        raise ValueError('Wait for the grid control command to complete.')
    require_grid_idle(database,str(run['user_id']),str(run['exchange_connection_id']))
    assert_live()
    old=batch['quote']
    fresh=snapshot(database,client,symbol,old['count'],prices=old['prices'])
    if (not fresh['affordable'] or num(fresh['marginUsdt'])>num(old['marginUsdt'])
            or num(fresh['totalUsdt'])>num(old['totalUsdt']) or fresh['size']!=old['size']
            or fresh['average']!=old['average']
            or (symbol.get('_lifebuoy') and fresh.get('parallelPairs',[])!=old.get('parallelPairs',[]))):
        save_state(database,batch_id,'QUOTED','The calculation has been updated. Check the amounts and click Apply again.',quote=fresh)
        return view(get_batch(database,batch_id,symbol['run_id']))
    save_state(database,batch_id,'PREPARED',quote=fresh)
    try:
        margin=num(fresh['marginUsdt'])
        if margin:
            assert_live()
            save_state(database,batch_id,'MARGIN_SUBMITTING',margin_sent_ms=int(time.time()*1000))
            try:
                response=client.add_margin(symbol['symbol'],str(margin))
            except BybitError as exc:
                save_state(database,batch_id,'ABORTED' if exc.rejected else 'UNCERTAIN',
                           'Margin rejected; BUY has not been sent.' if exc.rejected else 'The margin-transfer outcome is unconfirmed. Retrying is prohibited; BUY orders have not been submitted.')
                return view(get_batch(database,batch_id,symbol['run_id']))
            save_state(database,batch_id,'MARGIN_ACCEPTED',margin_response=response)
            batch=get_batch(database,batch_id,symbol['run_id'])
            if not confirm_margin(database,client,symbol,batch):
                save_state(database,batch_id,'MARGIN_ACCEPTED','Awaiting exchange confirmation of margin. BUY orders have not been submitted; calculate again after reconciliation.')
                return view(get_batch(database,batch_id,symbol['run_id']))
        save_state(database,batch_id,'READY',margin_confirmed=True)
        # Account cash, filters and the downside path are checked again after
        # collateral arrives. Do not spend a top-up if anything moved unsafely.
        check=snapshot(database,client,symbol,fresh['count'],prices=fresh['prices'],target=num(fresh['targetDistancePct'])/100)
        if (check['size']!=fresh['size'] or check['average']!=fresh['average']
                or num(check['marginUsdt'])>0 or not check['affordable']
                or (symbol.get('_lifebuoy') and check.get('parallelPairs',[])!=fresh.get('parallelPairs',[]))):
            raise ValueError('After the top-up, conditions changed. Margin is left in the position, BUY orders are not sent.')
        assert_live()
        from .grid_geometry import extra_capital
        previous=extra_capital(symbol)
        capital=dict(generation=str(symbol['cycle_generation']),
            quantity=str(num(previous.get('quantity',0))+num(fresh['quantityPerBuy'])*fresh['count']),
            freeUsdt=str(num(previous.get('freeUsdt',0))+num(fresh['buyReserveUsdt'])+num(fresh['feeReserveUsdt'])))
        with database.connect() as db:
            if not symbol.get('_lifebuoy'):
                db.execute('UPDATE grid_run_symbols SET extra_buy_capital=%s WHERE run_id=%s AND symbol=%s',
                           (Jsonb(capital),*scope(symbol)[:2]))
            for price in fresh['prices']:
                order_id=str(uuid.uuid4());link='xeb'+uuid.uuid4().hex
                db.execute('''INSERT INTO grid_orders (id,run_id,symbol,cycle_number,level_index,
                    order_link_id,role,side,order_type,price,quantity,status,reduce_only,post_only,response_price,extra_buy_batch_id)
                    VALUES (%s,%s,%s,%s,0,%s,'CELL_BUY','Buy','Limit',%s,%s,'EXTRA_BUY_READY',false,true,%s,%s)''',
                    (order_id,*scope(symbol),link,price,fresh['quantityPerBuy'],num(price)+num(fresh['step']),batch_id))
            db.execute("UPDATE grid_extra_buy_batches SET status='ORDERS_SUBMITTING',updated_at=now() WHERE id=%s",(batch_id,))
        with database.connect() as db:
            orders=db.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=%s ORDER BY price DESC',(batch_id,)).fetchall()
        from .exchange.grid_margin import current_collateral
        for order in orders:
            assert_live()
            # A SELL fill or another account action between sends invalidates
            # the untouched remainder. Already accepted orders are reconciled.
            current=next((p for p in client.position(symbol['symbol']).get('list',[]) if p['symbol']==symbol['symbol']),{})
            book=client.orderbook(symbol['symbol'])
            if symbol.get('_lifebuoy'):
                from .grid_lifebuoy import portfolio
                if portfolio(database,client,symbol,admission=True)!=fresh.get('parallelPairs',[]):
                    raise ValueError('Other pairs changed before sending BUY; accepted orders have been saved, a new calculation is needed.')
            if (num(current.get('size'))!=num(fresh['size']) or num(current.get('avgPrice'))!=num(fresh['average'])
                    or current_collateral(current,fresh['risk'])<num(fresh['risk']['collateral'])+margin*num(fresh['risk']['marginMultiplier'])-num(fresh['size'])*num(fresh['tick'])
                    or num(order['price'])>=min(num(current.get('markPrice')),num(book['b'][0][0]))):
                raise ValueError('The market or position has changed: the remaining BUY orders are not sent, the accepted ones remain in the grid.')
            with database.connect() as db:
                db.execute("UPDATE grid_orders SET status='SUBMISSION_UNCERTAIN' WHERE id=%s",(order['id'],))
            try:
                result=client.place_order(symbol=symbol['symbol'],side='Buy',order_type='Limit',
                    quantity=str(order['quantity']),price=str(order['price']),order_link_id=order['order_link_id'],
                    time_in_force='PostOnly',reduce_only=False)
            except BybitError as exc:
                if exc.rejected:
                    with database.connect() as db:
                        db.execute("UPDATE grid_orders SET status='REJECTED' WHERE id=%s",(order['id'],))
                raise
            if not result.get('orderId'):
                raise ValueError('The exchange did not return the BUY ID. Re-submission is prohibited.')
            with database.connect() as db:
                db.execute("UPDATE grid_orders SET status='SUBMITTED',exchange_order_id=%s WHERE id=%s",(str(result['orderId']),order['id']))
        save_state(database,batch_id,'DONE','Margin confirmed; additional PostOnly BUY orders have been sent.')
    except Exception as exc:
        # Includes interruption at any persisted pre-send boundary. Only reads
        # may resolve uncertainty; successful margin is never auto-withdrawn.
        reconcile(database,client,symbol,batch_id,message=str(exc))
    return view(get_batch(database,batch_id,symbol['run_id']))


def reconcile(database, client, symbol, batch_id, *, message=''):
    batch=get_batch(database,batch_id,symbol['run_id'])
    status=batch['status']
    if status in TERMINAL or status=='QUOTED':
        return False
    if status in {'MARGIN_SUBMITTING','UNCERTAIN'} and not batch['margin_confirmed']:
        save_state(database,batch_id,'UNCERTAIN','Margin transfer has not been confirmed. Repetition is prohibited, verification with the exchange is required.')
        return True
    if status=='MARGIN_ACCEPTED':
        if not confirm_margin(database,client,symbol,batch):
            return True
        save_state(database,batch_id,'ABORTED','The margin is confirmed and left in the position. BUY not sent: new calculation required.',margin_confirmed=True)
        return False
    uncertain=False;sent=False
    with database.connect() as db:
        orders=db.execute('SELECT * FROM grid_orders WHERE extra_buy_batch_id=%s',(batch_id,)).fetchall()
    for order in orders:
        if order['status']=='EXTRA_BUY_READY':
            with database.connect() as db:
                db.execute("UPDATE grid_orders SET status='CANCELLED' WHERE id=%s",(order['id'],))
        elif order['status']=='SUBMISSION_UNCERTAIN':
            rows=client.order_history(symbol['symbol'],order_link_id=order['order_link_id']).get('list') or []
            from .grid_buy_pause import exact_buy_fact
            if not rows:
                uncertain=True
                continue
            fact,_=exact_buy_fact(order,rows)
            if (num(fact.get('price'))!=num(order['price']) or fact.get('reduceOnly') is not False
                    or fact.get('timeInForce') not in {'PostOnly','GTX'}):
                raise ValueError('The exchange has not confirmed the price and PostOnly of the additional BUY.')
            with database.connect() as db:
                db.execute("UPDATE grid_orders SET status='SUBMITTED',exchange_order_id=%s WHERE id=%s",(str(fact['orderId']),order['id']))
            sent=True
        elif order.get('exchange_order_id'):
            sent=True
    save_state(database,batch_id,'UNCERTAIN' if uncertain else 'DONE' if sent else 'ABORTED',
               message or ('BUY confirmation is expected, repetition is prohibited.' if uncertain else
               'The reconciliation is complete. Unsent BUY orders are canceled; the added margin remains in the position.'))
    return uncertain


def reconcile_pending(database,client,symbol):
    with database.connect() as db:
        batches=db.execute("SELECT id FROM grid_extra_buy_batches WHERE run_id=%s AND symbol=%s AND status NOT IN ('QUOTED','DONE','ABORTED') ORDER BY created_at",(symbol['run_id'],symbol['symbol'])).fetchall()
    pending=False
    for b in batches:
        pending=reconcile(database,client,symbol,b['id']) or pending
    return pending
