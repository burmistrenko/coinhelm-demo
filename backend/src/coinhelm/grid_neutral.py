"""Shared signed Grid lifecycle for Neutral and directional SHORT runs.

Each interval owns one leg, then its opposite at the other boundary. Native
one-way netting determines the account position. Intent is durable before every
one-shot send; unknown outcomes are resolved by identity, never replayed.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from uuid import uuid4
from psycopg.types.json import Jsonb
from .multi_grid import _free_usdt, _snap_up
from .grid_neutral_portfolio import spendable
from .grid_neutral_protection import observe
from .grid_short import is_short, next_cycle_allowed, plan_short, reduce_only

D=Decimal
ZERO=D('0')
TERMINAL={'FILLED','CANCELLED','REJECTED'}


def number(value):
    n=D(str(value))
    if not n.is_finite():raise ValueError('Invalid numeric value in Neutral Grid.')
    return n


def text(n):return format(number(n).normalize(),'f')


def allowed(account):
    if account.get('exchange') not in {'BYBIT','BINANCE'} or account.get('trading_mode') not in {'DEMO','LIVE'}:
        raise ValueError('Neutral Grid is available on Bybit and Binance in Demo and Live modes.')


def entry_enabled(account):
    if not account:
        return False
    return account['trading_mode'] == 'DEMO' or (
        account['trading_mode'] == 'LIVE' and account.get('live_trading_enabled') is True
        and account.get('verification_status') == 'ok'
    )


def require_entry(account):
    if not entry_enabled(account):
        raise ValueError('To start, enable LIVE trading on a verified account.')


def entry_account(db, connection_id, *, lock=False):
    query = """
        SELECT exchange,trading_mode,live_trading_enabled,verification_status FROM exchange_connections WHERE id=%s
    """
    return db.execute(query + (' FOR SHARE' if lock else ''), (connection_id,)).fetchone()


def plan_grid(config,instrument,ticker,fee,available,*,fixed_qty=None):
    budget=number(config['budget']);leverage=number(config['leverage']);step=number(config['stepPct'])
    cells=config['cellsPerSide']
    if type(cells) is not int or not 1<=cells<=20 or budget<=0 or not 0<step<100:
        raise ValueError('Specify a positive budget, pitch, and 1 to 20 cells on each side.')
    lf=instrument['leverageFilter'];lot=instrument['lotSizeFilter'];tick=number(instrument['priceFilter']['tickSize']);qstep=number(lot['qtyStep'])
    if instrument.get('status')!='Trading' or not number(lf['minLeverage'])<=leverage<=number(lf['maxLeverage']):
        raise ValueError('The exchange has not confirmed the instrument or the selected leverage.')
    if tick<=0 or qstep<=0 or number(lf['leverageStep'])<=0 or leverage%number(lf['leverageStep'])!=0:
        raise ValueError('Exchange tick and quantity step sizes are unconfirmed.')
    maker=number(fee['makerFeeRate']);taker=number(fee['takerFeeRate'])
    if not 0<=maker<1 or not 0<=taker<1:raise ValueError('fee not confirmed.')
    center=(number(ticker['markPrice'])/tick).to_integral_value(rounding=ROUND_HALF_UP)*tick
    spacing=(center*step/100/tick).to_integral_value(rounding=ROUND_HALF_UP)*tick
    prices=[center+spacing*i for i in range(-cells,cells+1)]
    if spacing<=0 or min(prices)<=0 or len(set(prices))!=len(prices):raise ValueError('The pitch or range is incorrect.')
    # Reserve all interval orders at their upper price, opening and closing fee
    # assumptions included. This is a planning cap, not an exchange sub-wallet.
    cap=sum(prices[1:],ZERO)
    from .trading_budget import grid_capital
    qty=(budget/grid_capital(cap,leverage,maker,taker)/qstep).to_integral_value(rounding=ROUND_DOWN)*qstep
    if fixed_qty is not None:
        # the liquidation reserve is taken from the budget first;
        # the ladder lot is what remains (grid_neutral_reserve.size).
        qty=min(qty,number(fixed_qty))
    if qty<number(lot['minOrderQty']) or qty>number(lot.get('postOnlyMaxOrderQty') or lot['maxOrderQty']):
        raise ValueError('The budget does not correspond to the minimum/maximum volume of the exchange.')
    if qty*min(prices)<number(lot['minNotionalValue']):raise ValueError('The cell notional is below the exchange minimum.')
    worst_cell_net = qty * spacing - qty * (prices[-1] + prices[-2]) * max(maker, taker)
    minimum = config.get('minNetProfitUsdt')
    if worst_cell_net <= ZERO or minimum is not None and worst_cell_net < number(minimum):
        from .grid_net_diagnostic import NetProfitError, detail
        raise NetProfitError(detail(quantity=qty,low=prices[-2],high=prices[-1],center=center,
            tick=tick,minimum=minimum or ZERO,low_fee=max(maker,taker),high_fee=max(maker,taker),
            step=step,config=config,direction='NEUTRAL'))
    if available is None or available<budget:raise ValueError('There are not enough confirmed free USDT.')
    if not max(prices[:cells])<number(ticker['ask1Price']) or not min(prices[cells+1:])>number(ticker['bid1Price']):
        raise ValueError('The price has left the central gap. Recalculate Neutral Grid.')
    from .grid_tp_policy import POLICY as TP_POLICY, target as edge_tp
    return dict(tpReferencePolicy=config.get("_tpReferencePolicy",TP_POLICY),
                automaticTakeProfitLongPrice=text(edge_tp(prices[-1],tick,1)),
                automaticTakeProfitShortPrice=text(edge_tp(prices[0],tick,-1)),
                takeProfitLongPrice=text(edge_tp(prices[-1],tick,1,config.get("takeProfitPct"))),
                takeProfitShortPrice=text(edge_tp(prices[0],tick,-1,config.get("takeProfitPct"))),
                neutralInventoryPolicy=config.get('_neutralInventoryPolicy','LEGACY'),
                priceTick=text(tick),config=config,symbol=config['symbol'],budget=text(budget),leverage=text(leverage),
                prices=list(map(text,prices)),quantity=text(qty),maxPositionQty=text(qty*cells),
                stepPct=text(spacing/center*100),makerFeeRate=text(maker),takerFeeRate=text(taker),
                feeSource=fee['source'],marginMode='ISOLATED_MARGIN',stopLossEnabled=config.get('stopLossPct') is not None,
                worstCellNetUsdt=text(worst_cell_net),
                autoMarginEnabled=config.get('autoMarginEnabled', False) is True)


def flat_account(client,symbol):
    admission=client.neutral_admission(symbol)
    if admission.get('marginMode')!='ISOLATED_MARGIN' or admission.get('openingAllowed') is not True:
        raise ValueError('Neutral Grid requires confirmed Isolated and One-way mode.')
    p,qty=native_position(client,symbol)
    orders = client.neutral_open_orders(symbol).get('list')
    if not isinstance(orders, list):
        raise ValueError('The exchange has not confirmed the list of open orders.')
    if qty!=0 or orders:
        raise ValueError('To launch, you need a free coin without a position or orders.')


def check_live_close_capacity(mode, instrument, plan):
    if mode != 'LIVE':
        return
    limit = instrument['lotSizeFilter'].get('maxMktOrderQty')
    if limit in (None, '') or number(limit) < number(plan['maxPositionQty']):
        raise ValueError('The exchange has not confirmed the market closure of the entire maximum grid volume.')


def fee_facts(client,config,mode):
    from .exchange.fee_evidence import require_fee
    return require_fee(client, config['symbol'], mode)


def require_calculator_symbol_free(db, account_id, symbol):
    occupied = db.execute("""
        SELECT 1 FROM calculator_orders WHERE exchange_connection_id=%s AND symbol=%s
        AND status IN ('SUBMITTING','SUBMITTED','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')
    """, (account_id, symbol)).fetchone()
    if occupied:
        raise ValueError(f'The {symbol} pair is occupied by the Calculator.')


def require_no_native_uncertainty(db, account, symbol):
    """Demo only: a coin of this Demo account whose earlier ordinary LONG TP/SL change has an
    unconfirmed native outcome opens no new Neutral/SHORT exposure (shared read-only guard, any earlier
    run). Live/legacy admission is unchanged (no query). Raises a ValueError with the user-facing reason."""
    if account.get('trading_mode') != 'DEMO':
        return
    from .grid_protection_admission import require_no_native_uncertainty as require
    require(db, str(account['user_id']), str(account['id']), [symbol])


def opening_uncertainty_hold(worker, run, orders):
    """Demo only: opening boundary of a signed run (STARTING, or RUNNING with nothing of this
    run sent yet). A run created before the uncertainty marker therefore cannot open after it. Visible,
    non-terminal wait; no leverage write, no opening order. Runs that already own native exposure keep
    their existing management (closes, protection, stop) unchanged."""
    if run.get('trading_mode') != 'DEMO' or run['status'] not in {'STARTING', 'RUNNING'}:
        return False
    if any(o['status'] != 'WAITING' or o.get('exchange_order_id') for o in orders):
        return False
    from .grid_protection_admission import account_uncertainty, entry_hold_text
    with worker.database.connect() as db:
        held = account_uncertainty(db, str(run['user_id']), str(run['exchange_connection_id']), [run['symbol']])
        if not held:
            return False
        reason = entry_hold_text(run['symbol'])
        if run.get('error_text') != reason:
            db.execute("UPDATE neutral_grid_runs SET error_text=%s WHERE id=%s AND status IN ('STARTING','RUNNING')",
                       (reason, run['id']))
            journal(db, run['id'], 'NATIVE_PROTECTION_UNCERTAINTY_HOLD',
                    {'commandId': held['uncertain_command_id'], 'symbol': run['symbol']})
    return True


def ordinary_failed_starts(db, account_id, symbol, *, run_ids=None):
    # run_ids=None keeps the original full-symbol query. A given
    # collection restricts the SAME predicate to those claims; empty -> no claims.
    selected = ''
    params = (account_id, symbol)
    if run_ids is not None:
        run_ids = [str(run_id) for run_id in run_ids]
        if not run_ids:
            return []
        selected = ' AND s.run_id=ANY(%s::uuid[])'
        params = (account_id, symbol, run_ids)
    claims = db.execute("""
        SELECT s.run_id,
            (s.status='ERROR' AND r.status NOT IN ('STARTING','STOPPING')
             AND s.stopped_at IS NOT NULL AND s.error_text IS NOT NULL
             AND s.cycle_number=0 AND s.completed_cells=0 AND s.final_close_order_id IS NULL
             AND NOT EXISTS (
                 SELECT 1 FROM grid_orders o WHERE o.run_id=s.run_id AND o.symbol=s.symbol
                 AND NOT (o.role='ENTRY' AND o.status='REJECTED' AND o.exchange_order_id IS NULL
                          AND COALESCE(o.executed_quantity,0)=0 AND COALESCE(o.source_fill_quantity,0)=0)
             )
             AND NOT EXISTS (SELECT 1 FROM grid_completed_cycles c WHERE c.run_id=s.run_id AND c.symbol=s.symbol)
             AND NOT EXISTS (
                 SELECT 1 FROM grid_commands c WHERE c.run_id=s.run_id
                 AND (c.symbol=s.symbol OR c.symbol IS NULL)
                 AND (c.status IN ('PENDING','PROCESSING') OR c.margin_transfer_state IN ('SUBMITTING','UNCERTAIN'))
             )) AS failed_before_order
        FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
        WHERE r.exchange_connection_id=%s AND s.symbol=%s AND s.status NOT IN ('STOPPED','STOPPED_BY_SL')
    """ + selected + """
        ORDER BY s.run_id
    """, params).fetchall()
    if any(not row['failed_before_order'] for row in claims):
        raise ValueError('The coin is occupied by the regular Grid.')
    return [row['run_id'] for row in claims]


def quote(worker,account,config,*,predecessor=None):
    allowed(account);config={**config,'symbol':str(config['symbol']).strip().upper()}
    if not is_short(config):
        from .grid_neutral_inventory import POLICY
        config={**config,'_neutralInventoryPolicy':config.get('_neutralInventoryPolicy','LEGACY')}
    if not config['symbol'].endswith('USDT'):
        raise ValueError('Neutral Grid supports linear instruments settled in USDT.')
    with worker.database.connect() as db:
        if db.execute("""SELECT 1 FROM neutral_grid_runs WHERE exchange_connection_id=%s AND symbol=%s
            AND status<>'STOPPED' AND id IS DISTINCT FROM %s::uuid""",(account['id'],config['symbol'],predecessor)).fetchone():
            raise ValueError('This coin already has a Neutral Grid.')
        ordinary_failed_starts(db, account['id'], config['symbol'])
        require_calculator_symbol_free(db, account['id'], config['symbol'])
        require_no_native_uncertainty(db, account, config['symbol'])  # Demo only, no client yet
    with worker._client(str(account['user_id']),connection_id=str(account['id'])) as client:
        client.assert_neutral_environment(account['trading_mode'])
        client._neutral_portfolio_reader=True
        flat_account(client,config['symbol'])
        instrument=client.instrument_info(config['symbol'])['list'][0]
        ticker=client.neutral_ticker(config['symbol'])['list'][0]
        fee=fee_facts(client,config,account['trading_mode'])
        planner = plan_short if is_short(config) else plan_grid
        from .grid_reserve_first import apply_short
        available=spendable(worker.database,account['id'],
            _free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),exclude_run=predecessor,ordinary=True,client=client)
        plan=(lambda *args:apply_short(client,*args) if is_short(config) else planner(*args))(config,instrument,ticker,fee,available)
        if (not is_short(plan)
                and plan.get('neutralInventoryPolicy','LEGACY')=='LEGACY'):  # Live as well
            # Neutral reserves the liquidation edge first (3% beyond the
            # range edge after a whole side fills), like LONG/SHORT. Demo first.
            from .grid_neutral_reserve import size as reserve_size, POLICY as RESERVE_POLICY
            # edge 3% beyond the range (TRIGGER_PCT), same as LONG/SHORT.
            # The estimates for both worst sides are shown before the start even when no
            # reserve is needed.
            reserved_qty,reserve_proof=reserve_size(client,plan,instrument)
            if number(reserve_proof['liquidationReserveUsdt'])>ZERO:
                if reserved_qty<number(plan['quantity']):
                    plan=planner(config,instrument,ticker,fee,available,fixed_qty=reserved_qty)
                plan['liquidationReservePolicy']=RESERVE_POLICY
            plan['liquidationReserve']=reserve_proof
        if is_short(plan):
            from .grid_budget_geometry import validate_short_start
            validate_short_start(client,plan,instrument)
        check_live_close_capacity(account['trading_mode'], instrument, plan)
        plan.update(exchange=account['exchange'], tradingMode=account['trading_mode'])
        if is_short(plan) or plan.get('neutralInventoryPolicy','LEGACY')=='LEGACY':
            # Partial closing slices: Demo, and Live for new quotes only.
            from .grid_neutral_partial import POLICY as PARTIAL_POLICY
            plan['partialFillPolicy']=PARTIAL_POLICY
            # Opening freeze: Demo and Live
            # New quotes only.
            from .grid_opening_freeze import POLICY as FREEZE_POLICY
            plan['openingFreezePolicy']=FREEZE_POLICY
    identity=str(uuid4())
    with worker.database.connect() as db:
        db.execute('INSERT INTO neutral_grid_quotes(id,user_id,exchange_connection_id,plan) VALUES(%s,%s,%s,%s)',
                   (identity,account['user_id'],account['id'],Jsonb(plan)))
    from .repositories import GridRepository
    return dict(quoteId=identity,plan=plan,workerOnline=GridRepository(worker.database).worker_online())


def journal(db,run_id,kind,proof):
    db.execute('INSERT INTO neutral_grid_events(run_id,event_type,proof) VALUES(%s,%s,%s)',(run_id,kind,Jsonb(proof)))


def intent(db,run_id,interval,leg,side,price,qty,*,parent=None,attempt=0,kind='CELL',response_price=None,pair_quantity=None,time_in_force=None,
           slice=0,partial_source=None,partial_endpoint=None):
    identity=str(uuid4());link='chn'+identity.replace('-','')[:32]
    # A closing slice has no parent link (the source's single child stays
    # reserved for its full close); its (source, endpoint) index deduplicates.
    conflict='ON CONFLICT DO NOTHING' if partial_source is not None else 'ON CONFLICT(parent_id) DO NOTHING'
    row=db.execute('''INSERT INTO neutral_grid_orders(id,run_id,interval_index,leg,attempt,kind,side,price,quantity,order_link_id,status,parent_id,response_price,short_pair_quantity,time_in_force,
        slice,partial_source_id,partial_endpoint)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'WAITING',%s,%s,%s,%s,%s,%s,%s) '''+conflict+' RETURNING id',
        (identity,run_id,interval,leg,attempt,kind,side,number(price) if price is not None else None,number(qty),link,parent,response_price,pair_quantity,time_in_force,
         slice,partial_source,partial_endpoint)).fetchone()
    return row['id'] if row else None


def start(worker,account,quote_id,*,predecessor=None):
    allowed(account)
    require_entry(account)
    with worker.database.connect() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(account['id']),))
        q=db.execute('SELECT * FROM neutral_grid_quotes WHERE id=%s AND user_id=%s AND exchange_connection_id=%s FOR UPDATE',
                     (quote_id,account['user_id'],account['id'])).fetchone()
        if not q or q['plan'].get('restoreRunId'):raise ValueError('Launch calculation not found on this account.')
        from .grid_pair_step import POLICY as STEP_POLICY
        if predecessor is None and q['plan'].get('gridType') == 'SHORT' and q['plan']['config'].get('closingStrategy') == 'SOURCE_PAIRS_V1' and q['plan'].get('pairClosePolicy') != STEP_POLICY:
            raise ValueError('The paired quote is outdated. Recalculate the Grid: closing must be one step from actual entry.')
        if db.execute("""SELECT id FROM neutral_grid_runs WHERE exchange_connection_id=%s AND symbol=%s
            AND status<>'STOPPED' AND id IS DISTINCT FROM %s::uuid""",(account['id'],q['plan']['symbol'],predecessor)).fetchone():
            raise ValueError('This coin already has a Neutral Grid.')
        if predecessor is not None:
            previous = db.execute("""SELECT * FROM neutral_grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND symbol=%s AND status='RESTARTING' FOR UPDATE""",
                (predecessor, account['user_id'], account['id'], q['plan']['symbol'])).fetchone()
            if (not previous or not is_short(previous['plan']) or not is_short(q['plan'])
                    or not previous['short_restart_requested'] or not next_cycle_allowed(previous)):
                raise ValueError('SHORT re-entry canceled or cycle limit reached.')
        failed_starts = ordinary_failed_starts(db, account['id'], q['plan']['symbol'])
        for run_id in failed_starts:
            # Ordinary commands take the run lock first, so never wait while holding the account lock.
            locked = db.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked', (str(run_id),)).fetchone()
            if not locked['locked']:
                raise ValueError('The regular Grid still completes the coin verification. Restart after verification.')
        require_calculator_symbol_free(db, account['id'], q['plan']['symbol'])
        require_no_native_uncertainty(db, account, q['plan']['symbol'])  # Demo only, before client
        plan=q['plan'];config=plan['config']
        from .grid_neutral_inventory import POLICY as INVENTORY_POLICY
        if not is_short(plan) and plan.get('neutralInventoryPolicy')==INVENTORY_POLICY and account['trading_mode']=='LIVE':
            raise ValueError('Launch rules have been updated. Recalculate both ladders before opening a position.')
        if not is_short(plan) and plan.get('neutralInventoryPolicy')!=INVENTORY_POLICY and config.get('_neutralInventoryPolicy')!='LEGACY':
            raise ValueError('Recalculate Neutral: partial closing rules without reversal have changed.')
        if is_short(plan) and (not plan.get('requiresTwoSidedStart') or (plan.get('budgetSplit') or {}).get('policy')!='RESERVE_THEN_EQUAL_SIDES_V1'):
            raise ValueError('Launch rules have been updated. Recalculate both ladders before opening a position.')
        if is_short(plan):
            config={**config,'_tpCellIncluded':config.get('_tpCellIncluded',False)}
        if (plan.get('exchange'), plan.get('tradingMode')) != (account['exchange'], account['trading_mode']):
            raise ValueError('The exchange or account mode has changed. Recalculate Grid.')
        with worker._client(str(account['user_id']),connection_id=str(account['id'])) as client:
            client.assert_neutral_environment(account['trading_mode'])
            client._neutral_portfolio_reader=True
            flat_account(client,plan['symbol'])
            instrument=client.instrument_info(plan['symbol'])['list'][0]
            fresh_fee=fee_facts(client,config,account['trading_mode'])
            if (number(fresh_fee['makerFeeRate'])!=number(plan['makerFeeRate'])
                    or number(fresh_fee['takerFeeRate'])!=number(plan['takerFeeRate']) or fresh_fee['source']!=plan['feeSource']):
                raise ValueError('fees have changed. Recalculate Neutral Grid.')
            if (any(number(p)%number(instrument['priceFilter']['tickSize']) for p in plan['prices'])
                    or number(plan['quantity'])%number(instrument['lotSizeFilter']['qtyStep'])):
                raise ValueError('Exchange tick or quantity step sizes have changed. Recalculate Neutral Grid.')
            planner = plan_short if is_short(plan) else plan_grid
            f=planner(config,instrument,client.neutral_ticker(plan['symbol'])['list'][0],fresh_fee,
                spendable(worker.database,account['id'],_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),
                          exclude_run=predecessor,ordinary=True,client=client),**({'fixed_qty':number(plan['quantity'])} if is_short(plan) else {}))
            if is_short(f):
                from .grid_budget_geometry import validate_short_start
                validate_short_start(client,f,instrument)
            check_live_close_capacity(account['trading_mode'], instrument, plan)
            if not is_short(plan):
                # Frozen geometry and quantity; fresh book must still admit both sides.
                book=client.orderbook(plan['symbol'],limit=1);n=config['cellsPerSide']
                if not number(plan['prices'][n-1])<number(book['a'][0][0]) or not number(plan['prices'][n+1])>number(book['b'][0][0]):
                    raise ValueError('The price has moved away from the calculated center. Recalculate Grid.')
            if is_short(plan):
                fits=number(f['quantity'])>=number(plan['quantity'])
            else:
                # The ladder is frozen at the
                # quote, so the budget is checked against the frozen prices with fresh fees,
                # not against a ladder re-centred on the moving mark price.
                from .trading_budget import grid_capital
                qstep=number(instrument['lotSizeFilter']['qtyStep'])
                frozen_cap=sum((number(p) for p in plan['prices'][1:]),ZERO)
                frozen_lot=(number(plan['budget'])/grid_capital(frozen_cap,number(f['leverage']),number(fresh_fee['makerFeeRate']),
                         number(fresh_fee['takerFeeRate']))/qstep).to_integral_value(rounding=ROUND_DOWN)*qstep
                fits=frozen_lot>=number(plan['quantity'])
            if f['leverage']!=plan['leverage'] or not fits:
                raise ValueError('Constraints or budget have changed. Recalculate Grid.')
        identity=str(uuid4())
        fresh_account = entry_account(db, account['id'], lock=True)
        require_entry(fresh_account)
        if (fresh_account['exchange'], fresh_account['trading_mode']) != (plan['exchange'], plan['tradingMode']):
            raise ValueError('The exchange or account mode has changed. Recalculate Grid.')
        if failed_starts:
            if ordinary_failed_starts(db, account['id'], plan['symbol']) != failed_starts:
                raise ValueError('The state of the regular Grid has changed. Recalculate Grid.')
            db.execute("""
                UPDATE grid_run_symbols SET status='STOPPED',updated_at=now()
                WHERE run_id=ANY(%s::uuid[]) AND symbol=%s AND status='ERROR'
            """, (failed_starts, plan['symbol']))
        if predecessor is not None:
            db.execute("UPDATE neutral_grid_runs SET status='STOPPED',error_text=NULL WHERE id=%s", (predecessor,))
            journal(db, predecessor, 'NEXT_CYCLE', {'runId': identity})
        session = None
        if is_short(plan):
            from .grid_short_session import assign
            session = assign(db, account, plan, previous if predecessor is not None else None)
        db.execute("""
            INSERT INTO neutral_grid_runs(id,user_id,exchange_connection_id,symbol,status,plan,auto_margin_enabled,
                                          take_profit_pct,stop_loss_pct,short_previous_run_id,short_cycle_number,short_session_id,cycle_risk_budget_enabled,cycle_native_tp_enabled)
            VALUES(%s,%s,%s,%s,'STARTING',%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (identity,account['user_id'],account['id'],plan['symbol'],Jsonb(plan),plan.get('autoMarginEnabled',False),
              config.get('takeProfitPct'),config.get('stopLossPct'),predecessor,
              previous['short_cycle_number'] + 1 if predecessor is not None else 0,session,previous['cycle_risk_budget_enabled'] if predecessor is not None else is_short(plan),previous['cycle_native_tp_enabled'] if predecessor is not None else True))
        if is_short(plan):
            if number(plan['entryQuantity']) > ZERO:
                intent(db, identity, None, 0, 'Sell', config.get('entryPrice'), plan['entryQuantity'], kind='ENTRY')
            db.execute('DELETE FROM neutral_grid_quotes WHERE id=%s', (quote_id,))
        else:
            seed_cells(db, identity, plan, n)
        journal(db,identity,'START_REQUEST',plan)
        if failed_starts:
            journal(db, identity, 'ORDINARY_FAILED_STARTS_RELEASED', {'runIds': list(map(str, failed_starts))})
        return dict(runId=identity,status='STARTING')


def seed_cells(db, run_id, plan, center_index, *, leg=0):
    from .grid_pair_step import enabled as source_step_enabled
    from .grid_position_build import gradual
    first_close = center_index - max(0, int(number(plan['entryQuantity']) / number(plan['quantity'])) - 1) if is_short(plan) and gradual(plan) else 0
    for index in range(len(plan['prices']) - 1):
        if index < first_close:
            continue
        side = 'Buy' if index < center_index else 'Sell'
        price = plan['prices'][index if side == 'Buy' else index + 1]
        if side == 'Buy' and source_step_enabled(plan):
            from .grid_pair_step import initial_ladder, initial_steps, price as step_price
            price = (text(step_price(plan['entryReference'], plan['stepPct'], plan['priceTick'], direction=-1,
                        steps=initial_steps(plan,index,direction=-1))) if initial_ladder(plan) else plan['initialPairClosePrice'])
        intent(db, run_id, index, leg, side, price, plan['quantity'])


def order_fact(order,rows,plan=None,*,accept_owner_amend=False):
    exact=[r for r in rows if r.get('symbol')==order['symbol'] and r.get('orderLinkId')==order['order_link_id']
           and (not order.get('exchange_order_id') or str(r.get('orderId'))==str(order['exchange_order_id']))]
    if not exact:return None
    if len(exact)!=1:raise ValueError('Ambiguous Neutral Grid order.')
    r=exact[0]
    plan = plan or {}
    if (r.get('side')!=order['side']
            or str(r.get('positionIdx'))!='0' or not r.get('orderId')
            or r.get('reduceOnly') is not reduce_only(order, plan)
            or r.get('orderType') != ('Market' if order['price'] is None else 'Limit')):
        raise ValueError('The exchange has not confirmed the exact Neutral Grid order.')
    amended=(number(r['qty'])!=number(order['quantity'])
             or ((is_short(plan) or order['kind']=='TP') and order['price'] is not None and r.get('timeInForce') != (order.get('time_in_force') or 'PostOnly'))
             or (order['price'] is not None and number(r.get('price')) not in (number(order['price']), order.get('pending_price'))))
    if amended and not accept_owner_amend:
        raise ValueError('The exchange has not confirmed the exact Neutral Grid order.')
    if amended:
        # the SAME native order (exact id and link)
        # changed only in quantity/price/time-in-force was amended by the user on the
        # exchange. Accept the native facts instead of blocking the whole grid forever.
        r=dict(r,_ownerAmended=True)
    limit=number(r['qty']) if amended else number(order['quantity'])
    qty=number(r['cumExecQty'])
    if not 0<=qty<=limit or qty<number(order['executed_quantity']):raise ValueError('Incorrect execution of Neutral Grid.')
    if r['orderStatus']=='Filled' and qty!=limit:raise ValueError('The full filled quantity is unavailable.')
    return r


def cancel_for_reconciliation(worker, client, run, order, native_id):
    """A failed cancel is not a failed strategy or proof of native cancellation.

    Caller has durably claimed cancel_sent. Keep that claim on every outcome;
    exact order reconciliation settles fills/cancels without replaying the write.
    """
    try:
        client.cancel_order(run['symbol'], order_id=str(native_id))
    except Exception as exc:
        with worker.database.connect() as db:
            if getattr(exc, 'not_sent', False):
                db.execute("UPDATE neutral_grid_orders SET cancel_sent=false WHERE id=%s AND status='OPEN'", (order['id'],))
                journal(db, run['id'], 'CANCEL_DEFERRED', {'orderId':str(order['id']), 'nativeId':str(native_id), 'notSent':True})
                return
            journal(db, run['id'], 'CANCEL_AWAITING_RECONCILIATION', {
                'orderId': str(order['id']), 'nativeId': str(native_id),
                'error': str(exc), 'rejected': bool(getattr(exc, 'rejected', False)),
            })


def reconcile(worker,client,run,opened):
    with worker.database.connect() as db:
        orders=db.execute("SELECT * FROM neutral_grid_orders WHERE run_id=%s AND status NOT IN ('FILLED','CANCELLED','REJECTED') ORDER BY created_at",(run['id'],)).fetchall()
    uncertain=False
    cancelled_cell=False
    for o in orders:
        if o['status']=='WAITING':continue
        # Only this reconciliation may accept an owner amendment: it records the native
        # quantity/price at once, so every other exact check compares against them.
        o=dict(o,symbol=run['symbol']);r=order_fact(o,opened,run['plan'],accept_owner_amend=True)
        if r is None:r=order_fact(o,client.neutral_order_history(run['symbol'],order_link_id=o['order_link_id']).get('list',[]),run['plan'],accept_owner_amend=True)
        if r is None:uncertain=True;continue
        if r.get('_ownerAmended'):
            owner_price=number(r['price']) if o['price'] is not None and r.get('price') not in (None,'','0') else o['price']
            with worker.database.connect() as db:
                db.execute('UPDATE neutral_grid_orders SET quantity=%s,price=%s,pending_price=NULL,pending_response_price=NULL WHERE id=%s',
                           (number(r['qty']),owner_price,o['id']))
                journal(db,run['id'],'OWNER_AMEND_ACCEPTED',{'orderId':str(o['id']),'nativeOrderId':str(r['orderId']),
                    'before':{'quantity':text(o['quantity']),'price':text(o['price']) if o['price'] is not None else None},
                    'after':{'quantity':str(r['qty']),'price':str(r.get('price')),'timeInForce':r.get('timeInForce')}})
            o['quantity']=number(r['qty']);o['price']=owner_price;o['pending_price']=None
            o['proof']={**(o.get('proof') or {}),'ownerAmended':True}
            r={k:v for k,v in r.items() if k!='_ownerAmended'}
        native=r['orderStatus'];terminal=native in {'Filled','Cancelled','Rejected','Deactivated','PartiallyFilledCanceled'}
        # Binance may cancel a GTX order when an owned price amendment would
        # take liquidity. The native terminal fact is confirmed; replace the
        # logical intent once, never replay the amendment or an unknown send.
        retry_amend=(getattr(client,'exchange',None)=='BINANCE' and native=='Cancelled'
            and o['kind']=='CELL' and o.get('pending_price') is not None
            and not o['cancel_sent'] and number(r['cumExecQty'])==ZERO
            and r.get('orderType')=='Limit' and r.get('timeInForce')=='PostOnly')
        amend_price=o.get('pending_price');amend_response=o.get('pending_response_price')

        status='FILLED' if native=='Filled' else 'CANCELLED' if terminal else 'OPEN'
        with worker.database.connect() as db:
            if o['pending_price'] is not None and (terminal or o['pending_price'] == number(r['price'])):
                if o['pending_price'] == number(r['price']):
                    o['price'] = o['pending_price']
                    o['response_price'] = o['pending_response_price']
                    journal(db, run['id'], 'NATIVE_TP_PRICE_CONFIRMED' if o['kind']=='TP' else 'SHIFT_CONFIRMED', {'orderId': str(o['id']), 'price': text(o['price'])})
                db.execute('''UPDATE neutral_grid_orders SET price=%s,response_price=%s,pending_price=NULL,
                    pending_response_price=NULL WHERE id=%s''', (o['price'], o['response_price'], o['id']))
            from .grid_neutral_inventory import KEY, enabled as inventory_enabled
            native_proof={**r,**({KEY:o['proof'][KEY]} if KEY in (o.get('proof') or {}) else {}),
                          **({'ownerAmended':True} if (o.get('proof') or {}).get('ownerAmended') else {})}
            db.execute('UPDATE neutral_grid_orders SET status=%s,executed_quantity=%s,avg_price=%s,exchange_order_id=%s,proof=%s,updated_at=now() WHERE id=%s',
                       (status,number(r['cumExecQty']),number(r.get('avgPrice') or 0),r['orderId'],Jsonb(native_proof),o['id']))
            if inventory_enabled(run['plan']) and o['kind']=='CELL':continue
            if o['kind']=='CELL' and o['interval_index'] is None and KEY in (o.get('proof') or {}):continue
            from .grid_neutral_partial import enabled as partial_enabled, allocate as allocate_partial, full_close_quantity, opening as partial_opening
            if (partial_enabled(run['plan']) and native!='Filled' and number(r['cumExecQty'])>ZERO
                    and run['status'] not in {'STOPPING','POSITION_ONLY'} and not (run.get('cycle_tp_state') or {}).get('closing')):
                allocate_partial(db,client,run,o,number(r['cumExecQty']),terminal=terminal,native=r)
            if (o.get('proof') or {}).get(KEY,{}).get('restoreEight') and native=='Filled':
                index = o['interval_index']
                side = 'Sell' if o['side'] == 'Buy' else 'Buy'
                # Existing fills retain their leg numbers. Resume with an opening
                # (even) leg beyond this interval's history so later legs are free.
                latest_leg = db.execute(
                    """SELECT COALESCE(MAX(leg), 1) AS leg FROM neutral_grid_orders
                       WHERE run_id=%s AND interval_index=%s""",
                    (run['id'], index),
                ).fetchone()['leg']
                next_leg = 2 * (latest_leg // 2 + 1)
                intent(
                    db, run['id'], index, next_leg, side,
                    run['plan']['prices'][index + (side == 'Sell')],
                    run['plan']['quantity'], parent=o['id'],
                )
                journal(db, run['id'], 'EIGHT_RESTORE_CELL_FILLED', dict(orderId=str(o['id'])))
                continue
            if run['status'] in {'STOPPING','POSITION_ONLY'} or o['kind']!='CELL' or (run.get('cycle_tp_state') or {}).get('closing'):continue
            if native=='Filled':
                if o['time_in_force']=='FOK' and is_short(run['plan']):
                    journal(db,run['id'],'SHORT_RESEED_FILLED',dict(orderId=str(o['id']),nativeId=str(r['orderId'])))
                    db.execute('UPDATE neutral_grid_runs SET short_reseed_state=%s WHERE id=%s',
                        (Jsonb(dict(status='FILLED',message='Additional SELL filled. Placing the closing BUY; TP is preserved.')),run['id']))
                index=o['interval_index'];side='Sell' if o['side']=='Buy' else 'Buy'
                price=o['response_price'] or run['plan']['prices'][index+1 if side=='Sell' else index]
                from .grid_pair_step import enabled as source_step_enabled, price as source_step_price
                if source_step_enabled(run['plan']):
                    if side == 'Buy':
                        price = source_step_price(number(r['avgPrice']), run['plan']['stepPct'], run['plan']['priceTick'], direction=-1)
                    else:
                        from .grid_pair_fees import source_order
                        origin = source_order(worker.database, run, o)
                        from .grid_pair_step import initial_ladder
                        if not (origin['kind']=='ENTRY' and initial_ladder(run['plan']) or str(origin['id']) in run['plan'].get('initialLadderRecoveredSources',{})):
                            price = _snap_up(number(origin['avg_price']), number(run['plan']['priceTick']))
                close_quantity=o['short_pair_quantity'] or o['quantity']
                if partial_enabled(run['plan']) and partial_opening(run['plan'],o):
                    close_quantity=full_close_quantity(db,o,close_quantity)
                if close_quantity>ZERO:
                    intent(db,run['id'],index,o['leg']+1,side,price,close_quantity,parent=o['id'],
                           response_price=o['price'] if o['response_price'] is not None else None,slice=o.get('slice') or 0)
                else:
                    journal(db,run['id'],'PARTIAL_SLICES_COVER_FILL',dict(orderId=str(o['id'])))
                journal(db,run['id'],'LEG_FILLED',dict(orderId=str(o['id']),nativeOrderId=str(r['orderId']),side=o['side'],quantity=text(o['quantity'])))
            elif terminal:
                executed = number(r['cumExecQty'])
                if o['time_in_force']=='FOK' and is_short(run['plan']) and executed==0:
                    from .grid_short_reseed import restore_after_zero
                    if restore_after_zero(db,run,o):continue
                opening_repair = run['plan'].get('initialLadderOpeningRepairs',{}).get(str(o['id']))
                if opening_repair is not None:
                    if executed != ZERO:
                        raise ValueError('Partial fill while restoring the initial interval; reconciliation is required.')
                    intent(db,run['id'],o['interval_index'],o['leg'],o['side'],opening_repair,o['quantity'],
                           parent=o['id'],attempt=o['attempt']+1,response_price=run['plan']['prices'][o['interval_index']],slice=o.get('slice') or 0)
                    journal(db,run['id'],'INITIAL_LADDER_OPENING_REPLACED',{'orderId':str(o['id']),'price':opening_repair})
                elif retry_amend or o['short_pause_cancel'] or (executed==0 and client.neutral_retryable_cancel(r)):
                    remainder = o['quantity'] - executed
                    if remainder > ZERO:
                        if retry_amend:journal(db,run['id'],'OWNED_POSTONLY_AMEND_CANCELLED',dict(orderId=str(o['id']),nativeId=str(r['orderId']),target=str(amend_price)))
                        intent(db,run['id'],o['interval_index'],o['leg'],o['side'],amend_price if retry_amend else o['price'],remainder,parent=o['id'],
                               attempt=o['attempt']+1,response_price=amend_response if retry_amend else o['response_price'],
                               pair_quantity=o['short_pair_quantity'] or (o['quantity'] if executed else None),slice=o.get('slice') or 0)
                else:cancelled_cell=True
    if cancelled_cell:
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_runs SET status='ERROR',error_text='The cell is canceled or rejected. New orders are stopped; need verification.' WHERE id=%s AND status NOT IN ('STOPPED','STOPPING','POSITION_ONLY')",(run['id'],))
    return not (uncertain or cancelled_cell)


def native_position(client,symbol):
    rows=client.neutral_position(symbol).get('list',[])
    if len(rows)!=1 or any(p.get('symbol')!=symbol or p.get('size') in (None,'') for p in rows):
        raise ValueError('The exchange did not confirm the snapshot of the position.')
    if any(number(p['size'])<0 for p in rows):raise ValueError('Incorrect position volume.')
    nonzero=[p for p in rows if number(p.get('size') or 0)>0]
    if len(nonzero)>1 or any(str(p.get('positionIdx'))!='0' for p in rows):raise ValueError('One-way position mode is needed.')
    p=nonzero[0] if nonzero else next((p for p in rows if p.get('symbol')==symbol),{})
    if nonzero and (p.get('symbol')!=symbol or p.get('side') not in {'Buy','Sell'}):raise ValueError('The side of the position is not confirmed.')
    qty=number(p.get('size') or 0)*(1 if p.get('side')=='Buy' else -1)
    return p,qty


class NeutralFundsPending(Exception):
    """A read-only admission refusal; preserve the waiting intention."""


def send(worker,client,run,o,*,flat=False,entry_reference=None):
    cache=getattr(worker,'_pair_fee_source_cache',{})
    worker._pair_fee_source_cache=cache
    client._pair_source_fills=cache
    closing = reduce_only(o, run['plan'])
    if (o.get('proof') or {}).get('_neutralInventory',{}).get('restoreEight'):
        from .grid_neutral_eight_restore import guard
        guard(worker,client,run,o)
    from .grid_neutral_inventory import enabled as inventory_enabled, guard_send as inventory_guard
    if inventory_enabled(run['plan']) and o['kind']=='CELL':
        try:inventory_guard(worker,client,run,o)
        except ValueError as exc:raise NeutralFundsPending(str(exc)) from exc
    if is_short(run['plan']) and o['kind'] == 'CELL' and closing:
        position, quantity = native_position(client, run['symbol'])
        if quantity >= ZERO:
            raise RuntimeError('The closing BUY waits for SHORT confirmation.')
        fee = fee_facts(client, run['plan']['config'], run['trading_mode'])
        maker = max(number(fee['makerFeeRate']), number(run['plan']['makerFeeRate']))
        taker = max(number(fee['takerFeeRate']), number(run['plan']['takerFeeRate']))
        if not 0 <= maker < 1 or not 0 <= taker < 1:
            raise ValueError('The fee for the closing BUY has not been confirmed.')
        with worker.database.connect() as db:
            all_closing=db.execute("SELECT * FROM neutral_grid_orders WHERE run_id=%s AND kind='CELL' AND side='Buy' AND status NOT IN ('FILLED','CANCELLED','REJECTED')",(run['id'],)).fetchall()
        peers=[p for p in all_closing if p['id']!=o['id'] and p['interval_index']!=o['interval_index']]
        occupied=[v for peer in peers for v in (peer['price'],peer['pending_price']) if v is not None]
        from .grid_short import closing_buy_price,closing_buy_layout
        from .grid_directional_strategy import paired, short_source
        source_price=short_source(run,o,worker.database) if paired(run['plan']) else None
        source_fee = None
        source_steps = 1
        source_target = None
        if paired(run['plan']):
            from .grid_pair_fees import source_cost
            source_price, source_fee = source_cost(worker.database,client,run,o)
            from .grid_pair_step import initial_ladder, initial_steps
            from .grid_pair_fees import source_order
            origin = source_order(worker.database,run,o)
            source_target = run['plan'].get('initialLadderRecoveredSources',{}).get(str(origin['id']))
            if initial_ladder(run['plan']) and origin['kind']=='ENTRY':
                source_steps = initial_steps(run['plan'],o['interval_index'],direction=-1)
        book=client.orderbook(run['symbol'],limit=1)
        response=o['response_price'] or run['plan']['prices'][o['interval_index']+1]
        try:
            from .trading_budget import POLICY
            if not paired(run['plan']) and run['plan']['config'].get('shiftEnabled') and run['plan'].get('budgetAllocation')!=POLICY:
                proposal,spacing=closing_buy_layout(run,position,all_closing,book,number(run['plan']['priceTick']),maker,taker)
                item=next(v for v in proposal if v['id']==str(o['id']))
                price=number(item['target']);response=number(item['response'])
                # Never install a waiting rung on a physical neighbour that has
                # not yet completed its journaled move.
                if any(p['status']!='WAITING' and abs(price-number(v))<spacing
                       for p in peers for v in (p['price'],p['pending_price']) if v is not None):
                    raise ValueError('We prepare the place for the closing cell.')
                from .grid_ladder_layout import layout
                with worker.database.connect() as db:
                    db.execute("UPDATE neutral_grid_runs SET grid_shift_state=jsonb_set(COALESCE(grid_shift_state,'{}'::jsonb),ARRAY['sides'],COALESCE(grid_shift_state->'sides','{}'::jsonb) || %s) WHERE id=%s",
                               (Jsonb({'Buy':{'layout':layout(proposal,position['avgPrice'],physical=True)}}),run['id']))
            else:
                price=closing_buy_price(run['plan'],number(position['avgPrice']),number(o['quantity']),
                                        number(o['price']),occupied,maker,taker,book=book,source_price=source_price,source_fee_usdt=source_fee,source_steps=source_steps,source_target=source_target)
        except ValueError as exc:
            raise NeutralFundsPending(str(exc)) from exc
        native=client.neutral_open_orders(run['symbol']).get('list')
        if not isinstance(native,list):raise NeutralFundsPending('We confirm orders before closing.')
        with worker.database.connect() as db:
            tp_rows=db.execute("SELECT * FROM neutral_grid_orders WHERE run_id=%s AND kind='TP' AND status='OPEN'",(run['id'],)).fetchall()
        for tp_row in tp_rows:
            fact=order_fact({**tp_row,'symbol':run['symbol']},native,run['plan'])
            if not fact or price<=number(fact['price']):
                raise NeutralFundsPending('The closing BUY must be higher than the confirmed exchange TP. We update prices.')
        reserved=sum((number(v.get('leavesQty',v['qty'])) for v in native if v.get('side')=='Buy'),ZERO)
        fresh,signed=native_position(client,run['symbol'])
        if signed!=quantity or number(fresh['avgPrice'])!=number(position['avgPrice']):
            raise NeutralFundsPending('The position has changed; update the closing cells.')
        if reserved+number(o['quantity'])>abs(signed):raise NeutralFundsPending('The volume has already been reserved by other closing orders.')
        instrument = client.instrument_info(run['symbol'])['list'][0]
        if price * number(o['quantity']) < number(instrument['lotSizeFilter']['minNotionalValue']):
            raise NeutralFundsPending('The closing BUY is below the exchange minimum after accounting for the average position price.')
        if price != number(o['price']) or number(response)!=number(o['response_price'] or response):
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET price=%s,response_price=%s WHERE id=%s AND status='WAITING'",
                           (price, response, o['id']))
            o = {**o, 'price': price, 'response_price': response}
    if not is_short(run['plan']) and o['kind']=='CELL' and not inventory_enabled(run['plan']):
        fee = fee_facts(client,run['plan']['config'],run['trading_mode'])
        maker = max(number(fee['makerFeeRate']),number(run['plan']['makerFeeRate']))
        if o['leg'] % 2:
            from .grid_pair_fees import required_price
            bound=required_price(worker.database,client,run,o,maker)
            if (o['side']=='Buy' and number(o['price'])>bound) or (o['side']=='Sell' and number(o['price'])<bound):
                raise NeutralFundsPending('The Neutral pair boundary does not cover actual fees and minimum NET.')
        else:
            response=number(o['response_price'] or run['plan']['prices'][o['interval_index']+(1 if o['side']=='Buy' else 0)])
            opening=number(o['price']);quantity=number(o['quantity'])
            gross=quantity*(response-opening if o['side']=='Buy' else opening-response)
            minimum=number(run['plan']['config'].get('minNetProfitUsdt') or 0)
            from .grid_neutral_partial import enabled as partial_enabled
            if partial_enabled(run['plan']) and quantity<number(run['plan']['quantity']):  # Live as well
                # a reopened part needs the
                # proportional minimum, exactly like the part's close.
                from .grid_partial_core import part_minimum
                minimum=part_minimum(minimum,quantity,number(run['plan']['quantity']))
            if gross-quantity*(opening+response)*maker<minimum:
                raise NeutralFundsPending('The new Neutral pair does not cover confirmed fees and minimum NET.')
    if is_short(run['plan']) and o['kind']=='CELL' and o['side']=='Sell':
        from .grid_adaptive_ladder import free_sell_price,step_size
        with worker.database.connect() as db:
            peers=db.execute("SELECT id,status,price,pending_price FROM neutral_grid_orders WHERE run_id=%s AND kind='CELL' AND side='Sell' AND id<>%s AND interval_index IS DISTINCT FROM %s AND status NOT IN ('FILLED','CANCELLED','REJECTED')",(run['id'],o['id'],o['interval_index'])).fetchall()
        occupied=[v for p in peers for v in (p['price'],p['pending_price']) if v is not None]
        from .grid_pair_step import enabled as source_step_enabled
        if run.get('cycle_risk_budget_enabled'):
            window=run.get('cycle_risk_state') or {}
            if window.get('status')!='READY' or o['interval_index'] not in window.get('allowedIntervals',[]):
                raise NeutralFundsPending('The cell is waiting for a place in the confirmed budget window.')
            target=number(window['targets'][str(o['interval_index'])])
            spacing=step_size([{'price':p} for p in run['plan']['prices']])
            if not source_step_enabled(run['plan']) and any(abs(target-number(v))<spacing for peer in peers if peer['status']!='WAITING' for v in (peer['price'],peer['pending_price']) if v is not None):
                raise NeutralFundsPending('This level awaits confirmed price amendments to neighboring orders.')
        else:
            target=number(o['price']) if source_step_enabled(run['plan']) else free_sell_price(o['price'],step_size([{'price':p} for p in run['plan']['prices']]),occupied,number(run['plan']['priceTick']))
        if target!=number(o['price']):
            response=target-step_size([{'price':p} for p in run['plan']['prices']])
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET price=%s,response_price=%s WHERE id=%s AND status='WAITING'",(target,response,o['id']))
            o={**o,'price':target,'response_price':response}
        from .grid_short import validate_opening_closes
        position,signed=native_position(client,run['symbol'])
        from .grid_position_build import gradual, flat_admission
        gradual_flat = gradual(run['plan']) and signed == ZERO
        if signed>ZERO or (signed==ZERO and not gradual_flat):raise NeutralFundsPending('The opening SELL waits for SHORT confirmation.')
        fee=fee_facts(client,run['plan']['config'],run['trading_mode'])
        with worker.database.connect() as db:
            closing_peers=db.execute("SELECT price,pending_price FROM neutral_grid_orders WHERE run_id=%s AND kind='CELL' AND side='Buy' AND status NOT IN ('FILLED','CANCELLED','REJECTED')",(run['id'],)).fetchall()
        try:
            validate_opening_closes(run['plan'],number(position['avgPrice']) if signed else target,abs(signed),closing_peers,
                [dict(target=target,quantity=o['quantity'],response=o.get('response_price') or run['plan']['prices'][o['interval_index']])],
                max(number(fee['makerFeeRate']),number(run['plan']['makerFeeRate'])),
                max(number(fee['takerFeeRate']),number(run['plan']['takerFeeRate'])))
        except ValueError as exc:raise NeutralFundsPending(str(exc)) from exc
        if gradual_flat:
            native_open = client.neutral_open_orders(run['symbol']).get('list')
            if not isinstance(native_open,list):raise NeutralFundsPending('Open orders are unconfirmed.')
            try:
                flat_admission(client,symbol=run['symbol'],side='Sell',quantity=o['quantity'],price=target,
                    leverage=run['plan']['leverage'],budget=run['plan']['budget'],maker=fee['makerFeeRate'],
                    taker=fee['takerFeeRate'],tick=run['plan']['priceTick'],initial_reference=run['plan']['entryReference'],
                    other_openings=native_open)
            except ValueError as exc:raise NeutralFundsPending(str(exc)) from exc
        book=client.orderbook(run['symbol'],limit=1)
        if target<=number(book['b'][0][0]):raise NeutralFundsPending('SELL waits for a passive price above the market.')
    if not closing:
        if is_short(run['plan']) and run['plan'].get('retainedQuantity') and o['kind'] == 'CELL':
            from .grid_short_restoration import admit_opening
            admit_opening(worker, client, run)
        available=spendable(worker.database,run['exchange_connection_id'],
            _free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),exclude_run=run['id'],ordinary=True,client=client)
        fee=max(number(run['plan']['makerFeeRate']),number(run['plan']['takerFeeRate']))
        required=number(o['quantity'])*number(o['price'] if o['price'] is not None else entry_reference)*(1/number(run['plan']['leverage'])+2*fee)
        if available is None or available<required:
            raise NeutralFundsPending('The new cell is waiting for free USDT after the reserves of the remaining grids.')
    with worker.database.connect() as db:
        claimed=db.execute("""UPDATE neutral_grid_orders o SET status='SENT',updated_at=now() WHERE id=%s AND status='WAITING'
            AND EXISTS(SELECT 1 FROM neutral_grid_runs n JOIN exchange_connections a ON a.id=n.exchange_connection_id
              WHERE n.id=o.run_id AND ((((o.kind='CELL' AND n.status='RUNNING' AND NOT (%s AND n.stop_when_flat)
              AND (n.plan->>'gridType' IS DISTINCT FROM 'SHORT' OR o.side='Buy' OR n.short_pause_origin='NONE')
              AND NOT (n.opening_freeze IS NOT NULL AND o.interval_index IS NOT NULL AND o.side=n.opening_freeze->>'side'
                       AND (n.plan->>'gridType'='SHORT' OR o.leg %% 2 = 0)))
              OR (o.kind='ENTRY' AND n.status='STARTING' AND n.setup_phase='VERIFIED'))
              AND (a.trading_mode='DEMO' OR
              (a.trading_mode='LIVE' AND a.live_trading_enabled AND a.verification_status='ok')))
              OR (o.kind='CLOSE' AND n.status='STOPPING' AND n.exit_mode='CLOSE'
                AND (o.time_in_force IS DISTINCT FROM 'FOK' OR n.protection_trigger->>'reason'='GRID_UPSIDE_PROTECTION')))
              FOR SHARE OF n) RETURNING id""",(o['id'],flat)).fetchone()
        if not claimed:return
        journal(db,run['id'],'SEND',dict(orderId=str(o['id']),link=o['order_link_id']))
    try:
        r=client.place_order(symbol=run['symbol'],side=o['side'],order_type='Market' if o['price'] is None else 'Limit',
            quantity=text(o['quantity']),order_link_id=o['order_link_id'],price=text(o['price']) if o['price'] is not None else None,
            time_in_force=None if o['price'] is None else o.get('time_in_force') or 'PostOnly',reduce_only=closing)
    except Exception as exc:
        if getattr(exc, 'not_sent', False):
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET status='WAITING',proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s", (Jsonb(dict(error=str(exc),notSent=True)),o['id']))
                journal(db,run['id'],'SEND_DEFERRED',dict(orderId=str(o['id']),notSent=True))
            raise
        status='REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN'
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_orders SET status=%s,proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s",(status,Jsonb(dict(error=str(exc))),o['id']))
            if o['kind']=='CELL' and client.neutral_retryable_rejection(exc):
                replacement=intent(db,run['id'],o['interval_index'],o['leg'],o['side'],o['price'],o['quantity'],parent=o['id'],
                       attempt=o['attempt']+1,response_price=o['response_price'],pair_quantity=o['short_pair_quantity'],slice=o.get('slice') or 0)
                if replacement and (inventory_enabled(run['plan']) or (o.get('proof') or {}).get('_neutralInventory',{}).get('restoreEight')):
                    from .grid_neutral_inventory import KEY
                    db.execute('UPDATE neutral_grid_orders SET proof=%s WHERE id=%s',
                        (Jsonb({KEY:o['proof'][KEY]}),replacement))
                journal(db,run['id'],'POSTONLY_REJECTED',dict(orderId=str(o['id']),code=exc.ret_code))
                return
        raise
    with worker.database.connect() as db:
        db.execute('UPDATE neutral_grid_orders SET exchange_order_id=%s WHERE id=%s',(r.get('orderId'),o['id']))


def _pair_count(plan,orders):
    from .grid_neutral_partial import enabled as partial_enabled
    closes=[o for o in orders if o['kind']=='CELL' and o['status']=='FILLED' and o['leg']%2==1]
    if not partial_enabled(plan):return sum(1 for _ in closes)
    # Partial slices: count completed full-cell equivalents, not slice rows.
    return int((sum((number(o['executed_quantity']) for o in closes),ZERO)/number(plan['quantity'])).to_integral_value(rounding=ROUND_DOWN))


def snapshot(worker,client,run):
    opened=client.neutral_open_orders(run['symbol']).get('list')
    if not isinstance(opened, list):
        raise ValueError('The exchange has not confirmed the list of open orders.')
    order_observation={'nativeOpenOrderIds':[str(o['orderId']) for o in opened],
                       'ordersObservedAt':client._clock_ms(),'ordersReconciled':False}
    with worker.database.connect() as db:
        db.execute("UPDATE neutral_grid_runs SET snapshot=COALESCE(snapshot,'{}'::jsonb) || %s WHERE id=%s",(Jsonb(order_observation),run['id']))
    reconciled=reconcile(worker,client,run,opened)
    with worker.database.connect() as db:
        orders=db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s ORDER BY created_at',(run['id'],)).fetchall()
    from .grid_retained_tp import reconcile as reconcile_retained_tp
    run = reconcile_retained_tp(worker,client,run)
    ids={str(o['exchange_order_id']) for o in orders if o['exchange_order_id']};links={o['order_link_id'] for o in orders}
    if any(str(o.get('orderId')) not in ids and o.get('orderLinkId') not in links for o in opened):
        raise ValueError('A third-party order exists for this coin. New actions are blocked.')
    p,qty=native_position(client,run['symbol'])
    expected=sum((number(o['executed_quantity'])*(1 if o['side']=='Buy' else -1) for o in orders),ZERO)
    mark=number(p.get('markPrice') or client.neutral_ticker(run['symbol'])['list'][0]['markPrice'])
    from .grid_neutral_inventory import enabled as inventory_enabled
    data=dict(position=p,expectedQuantity=text(expected),signedQuantity=text(qty),markPrice=text(mark),
              pairs=(run['snapshot'].get('pairs',0) if inventory_enabled(run['plan']) else _pair_count(run['plan'],orders)),
              rangeState='INSIDE' if number(run['plan']['prices'][0])<=mark<=number(run['plan']['prices'][-1]) else 'OUTSIDE',
              observedAt=client._clock_ms(),**{**order_observation,'ordersReconciled':reconciled})
    native_tp=next((o for o in orders if o['kind']=='TP' and str(o['id'])==str(run.get('retained_tp_order_id') or (run.get('cycle_tp_state') or {}).get('orderId'))),None)
    if native_tp:
        data['nativeTakeProfit']=dict(mode=run.get('retained_tp_mode','SOFTWARE'),status=native_tp['status'],
            price=text(native_tp['price']),quantity=text(native_tp['quantity']-native_tp['executed_quantity']),
            exchangeOrderId=native_tp['exchange_order_id'])

    directional = is_short(run['plan'])
    exposure_ok = abs(qty) <= number(run['plan']['maxPositionQty']) and (not directional or qty <= 0)
    ready = reconciled and qty == expected
    observes_exit = (run['status'] in {'RUNNING', 'ERROR', 'POSITION_ONLY'} or
                     (directional and run['status'] == 'STARTING') or
                     (run['status'] == 'STOPPING' and run['exit_mode'] == 'KEEP_POSITION'))
    if exposure_ok and ready and observes_exit:
        entry = next((o['avg_price'] for o in orders if o['kind'] == 'ENTRY'), None) if directional else None
        protection = observe(run, p, qty, mark, short_entry=entry)
        if protection:
            data['exitProtection'] = protection
    with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET snapshot=%s,updated_at=now() WHERE id=%s',(Jsonb(data),run['id']))
    if not exposure_ok:raise ValueError('Neutral volume exceeded design limit.')
    return ready,opened,orders,data


def setup(worker,client,run):
    rows=client.neutral_position(run['symbol']).get('list',[])
    if not rows or any(str(p.get('positionIdx'))!='0' for p in rows):raise ValueError('The exchange has not confirmed One-way mode for the selected instrument.')
    if all(number(p['leverage'])==number(run['plan']['leverage']) for p in rows):return True
    if run['setup_phase']!='PLANNED':raise ValueError('Leverage is not yet confirmed after submission. The setting is not being resubmitted.')
    with worker.database.connect() as db:
        claimed = db.execute("""
            UPDATE neutral_grid_runs n SET setup_phase='SENT' FROM exchange_connections a
            WHERE n.id=%s AND n.status='STARTING' AND n.setup_phase='PLANNED' AND a.id=n.exchange_connection_id
              AND (a.trading_mode='DEMO' OR (a.trading_mode='LIVE' AND a.live_trading_enabled AND a.verification_status='ok'))
            RETURNING n.id
        """, (run['id'],)).fetchone()
        if not claimed:
            return False
        journal(db,run['id'],'LEVERAGE_SENT',dict(leverage=run['plan']['leverage']))
    client.set_leverage(run['symbol'],run['plan']['leverage'])
    return all(number(p['leverage'])==number(run['plan']['leverage']) for p in client.neutral_position(run['symbol'])['list'])


def stopping(worker,client,run,opened,orders,data,ready=True):
    keep_tp=run['exit_mode']=='KEEP_POSITION' and run.get('cycle_native_tp_enabled') and number(data['signedQuantity'])!=0
    active=[o for o in orders if o['kind']!='CLOSE' and not (keep_tp and o['kind']=='TP') and o['status'] not in TERMINAL]
    for o in active:
        if o['status']=='WAITING':
            with worker.database.connect() as db:db.execute("UPDATE neutral_grid_orders SET status='CANCELLED' WHERE id=%s",(o['id'],))
            continue
        matches=[r for r in opened if r.get('orderLinkId')==o['order_link_id'] and str(r.get('orderId'))==str(o['exchange_order_id'])]
        if matches and not o['cancel_sent']:
            with worker.database.connect() as db:db.execute('UPDATE neutral_grid_orders SET cancel_sent=true WHERE id=%s',(o['id'],))
            cancel_for_reconciliation(worker,client,run,o,matches[0]['orderId'])
    remaining_opened=[r for r in opened if not (keep_tp and any(o['kind']=='TP' and str(o['exchange_order_id'])==str(r.get('orderId')) for o in orders))]
    if active or remaining_opened or not ready:return
    qty=number(data['signedQuantity'])
    if qty==0:
        from .grid_margin_return import neutral_return_pending
        if neutral_return_pending(worker.database,client,run):
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_runs SET error_text='The position is closed. We are waiting for confirmation of the margin return.' WHERE id=%s",(run['id'],))
            return
    if qty == 0 or run['exit_mode'] == 'KEEP_POSITION':
        status = 'POSITION_ONLY' if qty else 'STOPPED'
        with worker.database.connect() as db:
            if is_short(run['plan']) and not qty:
                current = db.execute('SELECT * FROM neutral_grid_runs WHERE id=%s FOR UPDATE', (run['id'],)).fetchone()
                if current['short_restart_requested'] and next_cycle_allowed(current):
                    status = 'RESTARTING'
                db.execute('UPDATE neutral_grid_runs SET short_cycle_closed_at=now() WHERE id=%s', (run['id'],))
            db.execute('UPDATE neutral_grid_runs SET status=%s,error_text=NULL,updated_at=now() WHERE id=%s', (status, run['id']))
            journal(db, run['id'], status, {'signedQuantity': text(qty)})
        return
    close=[o for o in orders if o['kind']=='CLOSE']
    from .grid_short_profit_exit import REASON as PROFIT_EXIT, quote as profit_exit_quote
    protective = (run.get('protection_trigger') or {}).get('reason') == PROFIT_EXIT
    retryable = close and close[-1]['status'] in TERMINAL and close[-1]['time_in_force'] == 'FOK'
    if protective and (not close or retryable):
        proof = profit_exit_quote(worker, client, run, orders, data, closing=True)
        with worker.database.connect() as db:
            db.execute('UPDATE neutral_grid_runs SET short_profit_exit_state=%s WHERE id=%s', (Jsonb(proof), run['id']))
            if proof['status'] == 'READY':
                intent(db, run['id'], None, 0, 'Buy', proof['limitPrice'], abs(qty), kind='CLOSE', time_in_force='FOK')
        return
    if retryable and not protective:
        with worker.database.connect() as db:
            intent(db, run['id'], None, 0, 'Sell' if qty > 0 else 'Buy', None, abs(qty), kind='CLOSE')
        return
    if not close:
        with worker.database.connect() as db:intent(db,run['id'],None,0,'Sell' if qty>0 else 'Buy',None,abs(qty),kind='CLOSE')
        return
    if close[-1]['status']=='WAITING':
        order = close[-1]
        if not protective and order['time_in_force'] == 'FOK':
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET price=NULL,time_in_force=NULL,quantity=%s WHERE id=%s AND status='WAITING'",
                           (abs(qty), order['id']))
            order = {**order, 'price': None, 'time_in_force': None, 'quantity': abs(qty)}
        if protective:
            proof = profit_exit_quote(worker, client, run, orders, data, closing=True)
            if proof['status'] != 'READY':
                with worker.database.connect() as db:
                    db.execute("UPDATE neutral_grid_orders SET status='CANCELLED' WHERE id=%s AND status='WAITING'", (order['id'],))
                return
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET price=%s,quantity=%s WHERE id=%s AND status='WAITING'",
                           (proof['limitPrice'], proof['quantity'], order['id']))
            order = {**order, 'price': number(proof['limitPrice']), 'quantity': number(proof['quantity'])}
        send(worker,client,run,order)
    elif close[-1]['status'] in TERMINAL:raise ValueError('Market closing was only partially filled. The remaining quantity needs verification.')


def trigger_protection(database, run, data, protection):
    proof = {**protection, 'markPrice': data['markPrice'],
             'signedQuantity': data['signedQuantity'], 'observedAt': data['observedAt']}
    with database.connect() as db:
        triggered = db.execute("""
            UPDATE neutral_grid_runs SET status='STOPPING', exit_mode='CLOSE', stop_when_flat=false,
                short_restart_requested=(plan->>'gridType'='SHORT' AND status IN ('RUNNING','ERROR')
                    AND NOT stop_when_flat AND %s='TAKE_PROFIT') IS TRUE,
                protection_trigger=%s, error_text=NULL, updated_at=now()
            WHERE id=%s AND protection_revision=%s AND (status IN ('RUNNING','ERROR','POSITION_ONLY')
              OR (status='STARTING' AND plan->>'gridType'='SHORT')
              OR (status='STOPPING' AND (exit_mode='KEEP_POSITION' OR protection_trigger->>'reason'='GRID_UPSIDE_PROTECTION')))
            RETURNING id
        """, (protection['reason'], Jsonb(proof), run['id'], protection['revision'])).fetchone()
        if triggered:
            journal(db, run['id'], 'EXIT_PROTECTION_TRIGGERED', proof)
    return bool(triggered)


def retain_when_live_disabled(database, run):
    if run['status'] not in {'STARTING', 'RUNNING', 'ERROR'} or entry_enabled(run):
        return run
    with database.connect() as db:
        changed = db.execute("""
            UPDATE neutral_grid_runs n SET status='STOPPING',exit_mode='KEEP_POSITION',stop_when_flat=false,
                error_text=NULL,updated_at=now()
            FROM exchange_connections a WHERE n.id=%s AND n.status IN ('STARTING','RUNNING','ERROR')
              AND a.id=n.exchange_connection_id AND a.trading_mode='LIVE'
              AND (a.live_trading_enabled IS NOT TRUE OR a.verification_status IS DISTINCT FROM 'ok')
            RETURNING n.id
        """, (run['id'],)).fetchone()
        if changed:
            journal(db, run['id'], 'LIVE_DISABLED_KEEP_POSITION', {})
    return {**run, 'status': 'STOPPING', 'exit_mode': 'KEEP_POSITION', 'stop_when_flat': False} if changed else run


def trigger_stop_when_flat(database, run, data):
    with database.connect() as db:
        changed = db.execute("""
            UPDATE neutral_grid_runs SET status='STOPPING',exit_mode='KEEP_POSITION',error_text=NULL,updated_at=now()
            WHERE id=%s AND status IN ('RUNNING','ERROR') AND stop_when_flat RETURNING id
        """, (run['id'],)).fetchone()
        if changed:
            journal(db, run['id'], 'STOP_WHEN_FLAT_TRIGGERED', {
                'signedQuantity': data['signedQuantity'], 'observedAt': data['observedAt'],
            })
    return bool(changed)


def start_short(worker, client, run, orders, data):
    from .grid_position_build import gradual
    if gradual(run['plan']) and number(run['plan']['entryQuantity']) == ZERO:
        if number(data['signedQuantity']) != ZERO or any(o['executed_quantity'] > 0 for o in orders):
            raise ValueError('Starting without a position requires confirmation that the position quantity is zero.')
        with worker.database.connect() as db:
            claimed=db.execute("UPDATE neutral_grid_runs SET status='RUNNING' WHERE id=%s AND status='STARTING' AND setup_phase='VERIFIED' RETURNING id",(run['id'],)).fetchone()
            if claimed:
                seed_cells(db,run['id'],run['plan'],run['plan']['centerIndex'])
                journal(db,run['id'],'GRADUAL_FLAT_START',{'entryQuantity':'0'})
        return
    entry, = (order for order in orders if order['kind'] == 'ENTRY')
    plan = run['plan']
    config = {**plan['config'],'_reserveAllocationPolicy':(plan.get('budgetSplit') or {}).get('allocationPolicy','UPFRONT_FULL_RESERVE_V1'),'_initialClosePolicy':plan.get('initialClosePolicy','LEGACY'),'_pairClosePolicy':plan.get('pairClosePolicy','LEGACY'),'_tpReferencePolicy':plan.get('tpReferencePolicy','LEGACY'),'_takeProfitReference':plan.get('takeProfitReference','ENTRY'),
              '_budgetAllocation':plan.get('budgetAllocation','LEGACY'),
              '_tpCellIncluded':plan['config'].get('_tpCellIncluded',False),
              '_autoTpLayoutPolicy':plan.get('autoTpLayoutPolicy','LEGACY')}
    if entry['status'] in {'CANCELLED', 'REJECTED'}:
        with worker.database.connect() as db:
            changed = db.execute("""
                UPDATE neutral_grid_runs SET status='STOPPING',exit_mode='KEEP_POSITION',updated_at=now()
                WHERE id=%s AND status='STARTING' RETURNING id
            """, (run['id'],)).fetchone()
            if changed:
                journal(db, run['id'], 'ENTRY_TERMINAL', {'status': entry['status'], 'signedQuantity': data['signedQuantity']})
        return
    if entry['status'] not in {'WAITING', 'FILLED'}:
        return

    instrument = client.instrument_info(run['symbol'])['list'][0]
    fee = fee_facts(client, config, run['trading_mode'])
    if entry['status'] == 'WAITING':
        if (number(fee['makerFeeRate']) != number(plan['makerFeeRate'])
                or number(fee['takerFeeRate']) != number(plan['takerFeeRate']) or fee['source'] != plan['feeSource']):
            raise ValueError('The fee rate changed after SHORT was calculated. Reconciliation required.')
        if (plan.get('budgetSplit') or {}).get('policy')!='RESERVE_THEN_EQUAL_SIDES_V1':
            raise ValueError('Recalculate SHORT: liquidation reserve first, then 50/50.')
        if number(data['signedQuantity']) != ZERO or client.neutral_open_orders(run['symbol']).get('list') != []:
            raise ValueError('SHORT entry requires exchange confirmation that the instrument has no position or orders.')
        book = client.orderbook(run['symbol'], limit=1)
        current = {'bid1Price': book['b'][0][0], 'ask1Price': book['a'][0][0]}
        available = spendable(worker.database, run['exchange_connection_id'],
            _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'), exclude_run=run['id'], ordinary=True,client=client)
        if available is None or available < number(plan['budget']):
            raise NeutralFundsPending('The SHORT entry is waiting for free USDT after the reserves of the remaining grids.')
        fresh = plan_short(config, instrument, current, fee, available, fixed_qty=number(plan['quantity']))
        from .grid_budget_geometry import validate_short_start
        validate_short_start(client,fresh,instrument)
        if fresh['entryQuantity'] != plan['entryQuantity']:
            raise ValueError('The exchange did not confirm the calculated volume of the SHORT entry.')
        if fresh.get('budgetSplit') and fresh['budgetSplit'] != plan.get('budgetSplit'):
            # Fresh reserve at entry replaces the quoted one.
            with worker.database.connect() as db:
                db.execute("""UPDATE neutral_grid_runs SET plan=jsonb_set(jsonb_set(plan,'{budgetSplit}',%s),
                    '{config,_reserveFirst}',%s) WHERE id=%s""",(Jsonb(fresh['budgetSplit']),Jsonb(fresh['budgetSplit']),run['id']))
                journal(db,run['id'],'ENTRY_RESERVE_REFRESHED',{'planned':(plan.get('budgetSplit') or {}).get('liquidationReserveUsdt'),
                    'fresh':fresh['budgetSplit'].get('liquidationReserveUsdt'),'quantity':plan['quantity']})
        send(worker, client, run, entry, entry_reference=fresh['entryReference'])
        return

    avg = number(entry['avg_price'])
    if number(data['signedQuantity']) != -number(plan['entryQuantity']) or avg <= ZERO:
        raise ValueError('The full initial SELL fill and the corresponding SHORT position are not confirmed.')
    # Execution-derived maxima can change when this very entry becomes history.
    # An irreversible fill needs economic validation, not quote equality. Keep
    # both evidenced bounds; actual source fees are checked again on BUY send.
    current_fee = dict(fee)
    fee = {**fee, **{key: text(max(number(plan[key]), number(fee[key])))
                    for key in ('makerFeeRate', 'takerFeeRate')}}
    # This geometry activation preserves the confirmed fill; it is not a new
    # cash admission. Every opening SELL still needs fresh native budget proof.
    rebased = plan_short(config, instrument, {}, fee, number(plan['budget']),
                         fill_price=avg, fixed_qty=number(plan['quantity']),confirmed_fill=True)
    rebased.update(exchange=plan['exchange'], tradingMode=plan['tradingMode'])
    if plan.get('partialFillPolicy'):
        # Activation keeps the partial-fill rule frozen at quote time.
        rebased['partialFillPolicy'] = plan['partialFillPolicy']
    if plan.get('openingFreezePolicy'):
        rebased['openingFreezePolicy'] = plan['openingFreezePolicy']
    existing_tp = [o for o in orders if o['kind'] == 'TP' and o['status'] not in TERMINAL]
    if existing_tp:
        if (len(existing_tp) != 1 or existing_tp[0]['status'] != 'OPEN'
                or number(existing_tp[0]['price']) != number(plan['takeProfitPrice'])):
            raise ValueError('The previous TP has not been confirmed before SHORT activation.')
        if not ZERO < number(plan['takeProfitPrice']) < min(map(number, rebased['prices'][:rebased['centerIndex']])):
            raise ValueError('The confirmed TP cannot be placed beyond the BUY ladder after the SHORT fill.')
        # Protection may already have been installed while ENTRY was settling.
        # Seed the saved strategy without silently moving its confirmed TP.
        for key in ('takeProfitPrice', 'takeProfitReferencePrice', 'automaticTakeProfitPrice',
                    'automaticTpLayoutReferencePrice'):
            if key in plan:
                rebased[key] = plan[key]
    rebased['activationFeeReview'] = dict(saved={key: plan[key] for key in
        ('makerFeeRate', 'takerFeeRate', 'feeSource')}, current=current_fee,
        applied={key: fee[key] for key in ('makerFeeRate', 'takerFeeRate', 'source')})
    if (plan.get('budgetSplit') or {}).get('policy')=='RESERVE_THEN_EQUAL_SIDES_V1':
        rebased['budgetSplit']=plan['budgetSplit']
    with worker.database.connect() as db:
        activated = db.execute("""
            UPDATE neutral_grid_runs SET status='RUNNING',plan=%s,error_text=NULL,updated_at=now()
            WHERE id=%s AND status='STARTING' AND setup_phase='VERIFIED' RETURNING id
        """, (Jsonb(rebased), run['id'])).fetchone()
        if activated:
            seed_cells(db, run['id'], rebased, rebased['centerIndex'])
            journal(db, run['id'], 'ENTRY_CONFIRMED', {'price': text(avg), 'quantity': plan['entryQuantity'],
                'feeReview': rebased['activationFeeReview'], 'preservedNativeTp': bool(existing_tp)})



RECON_WAIT_TEXT='We expect an accurate reconciliation of executions and positions'
OUTSIDE_WAIT_TEXT='Price is outside the grid range: the cell waits for the price to return.'


def passed_close_price(run,o,signed,bid,ask):
    """a paired close (odd leg reducing the position) whose level the
    price has already passed in our favour is placed PostOnly at the best price on its own
    side of the book (Buy at bid, Sell at ask). Verified on Demo first, then enabled on Live."""
    if not outside_close_allowed(run,o,signed):  # Live as well
        return None
    if o['side']=='Buy' and number(o['price'])>=ask:
        return bid
    if o['side']=='Sell' and number(o['price'])<=bid:
        return ask
    return None


def outside_close_allowed(run,o,signed):
    """outside the Neutral range a paired close (odd leg) that reduces
    the current position may be sent; openings keep waiting. Demo 20.11, Live after owner
    yes (confirmed on Demo DOGE)."""
    if int(o.get('leg') or 0)%2!=1:
        return False
    return (o['side']=='Sell' and signed>0) or (o['side']=='Buy' and signed<0)

def tick(worker,client,run):
    client._coinhelm_current_fee={}
    run = retain_when_live_disabled(worker.database, run)
    ready,opened,orders,data=snapshot(worker,client,run)
    from .grid_signed_liquidation import reconcile as reconcile_external_close
    if reconcile_external_close(worker,client,run,orders,data):return
    from .grid_neutral_auto_margin import supervise
    protection = data.get('exitProtection') or {}
    if ready and protection.get('reason'):
        if trigger_protection(worker.database, run, data, protection):
            stopping(worker,client,{**run, 'exit_mode': 'CLOSE', 'protection_trigger': protection},opened,orders,data)
        return
    if run['status']=='STOPPING':
        # protection does not wait for reconciliation: a run stuck in STOPPING
        # must still see its liquidation risk.
        supervise(worker.database,client,run,data['position'],orders)
        stopping(worker,client,run,opened,orders,data,ready)
        return
    if not ready:
        with worker.database.connect() as db:db.execute("UPDATE neutral_grid_runs SET error_text=COALESCE(error_text,%s) WHERE id=%s",(RECON_WAIT_TEXT,run['id']))
        # the position and its liquidation price are read from the
        # exchange, not from the journal, so margin protection still runs while the
        # journal waits for reconciliation. Nothing else (orders, freeze) runs here.
        supervise(worker.database,client,run,data['position'],orders)
        return
    if run.get('error_text')==RECON_WAIT_TEXT:
        # the reconciliation hold is temporary; once the position and
        # journal match again the stale text must not keep the card red.
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_runs SET error_text=NULL WHERE id=%s AND error_text=%s",(run['id'],RECON_WAIT_TEXT))
        run={**run,'error_text':None}
    # money protection (category D) runs first, before
    # every step that may end the pass early, and in every status incl. ERROR.
    from .grid_neutral_freeze import supervise as supervise_freeze
    run = supervise_freeze(worker,client,run,orders,opened,data)
    margin_ok = supervise(worker.database,client,run,data['position'],orders)
    from .grid_neutral_reserve import supervise as supervise_reserve
    run = supervise_reserve(worker,client,run,orders,data)
    from .grid_neutral_partial import merge_parts
    if merge_parts(worker.database,run,orders):
        return  # the next pass works with the merged cells
    if broken_grid(worker,run,orders,data):
        return  # STOPPING/CLOSE on the next pass cancels the orders; the position is flat
    if is_short(run['plan']) and run['status']=='RUNNING' and number(data['signedQuantity']) != ZERO:
        from .grid_startup_reserve import ensure
        if not ensure(worker,client,run,run['plan'].get('budgetSplit'),signed=True):return
    from .grid_cycle_tp import supervise as supervise_cycle_tp
    from .grid_neutral_inventory import enabled as inventory_enabled
    inventory_prepares_closes=inventory_enabled(run['plan']) and run['status'] in {'STARTING','RUNNING'} and not (
        (run.get('cycle_tp_state') or {}).get('closing') or any(o['kind']=='TP' and o['executed_quantity']>0 for o in orders))
    if not inventory_prepares_closes and supervise_cycle_tp(worker,client,run,orders,data):
        # after the first TP fill the cycle closes through the
        # remaining TP and the tick returned here, so liquidation margin protection never ran
        # Verified on Demo first, then enabled on Live.
        # The protection runs at the start of every pass (margin_ok above).
        return
    flat = number(data['signedQuantity']) == ZERO
    from .grid_position_build import gradual
    if (flat and is_short(run['plan']) and gradual(run['plan']) and run['status']=='RUNNING'
            and not run['stop_when_flat'] and any(o['executed_quantity']>0 for o in orders)):
        with worker.database.connect() as db:
            changed=db.execute("UPDATE neutral_grid_runs SET status='STOPPING',exit_mode='KEEP_POSITION',short_restart_requested=%s,protection_trigger=%s WHERE id=%s AND status='RUNNING' RETURNING id",
                (next_cycle_allowed(run),Jsonb({'reason':'GRID_CELLS','source':'GRADUAL_FLAT'}),run['id'])).fetchone()
            if changed:journal(db,run['id'],'GRADUAL_CYCLE_FLAT',{'signedQuantity':'0'})
        return
    if flat and run.get('retained_tp_mode') in {'NATIVE','NATIVE_ERROR'} and run['status']=='POSITION_ONLY':
        tp=[o for o in orders if o['kind']=='TP' and o['executed_quantity']>0]
        if tp and all(o['status'] in TERMINAL for o in orders):
            from .grid_margin_return import neutral_return_pending
            if neutral_return_pending(worker.database,client,run):return
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_runs SET status='STOPPED',error_text=NULL WHERE id=%s AND status='POSITION_ONLY'",(run['id'],))
                journal(db,run['id'],'NATIVE_TP_FLAT',{'orderId':str(tp[-1]['id'])})
            return

    if flat and run['stop_when_flat'] and run['status'] in {'RUNNING', 'ERROR'}:
        if trigger_stop_when_flat(worker.database, run, data):
            stopping(worker,client,{**run, 'exit_mode': 'KEEP_POSITION'},opened,orders,data)
        return
    if protection.get('status') == 'UNCONFIRMED':
        raise RuntimeError('For TP/SL we expect a confirmed average position price and Mark Price.')
    if run['status']=='POSITION_ONLY':
        from .grid_margin_return import neutral_return_pending
        if neutral_return_pending(worker.database,client,run):
            return
    if not margin_ok:return
    if run['status']=='ERROR':return
    if opening_uncertainty_hold(worker, run, orders):
        return  # Demo opening boundary on a held coin; nothing new is sent
    if is_short(run['plan']) and run['status'] in {'RUNNING', 'POSITION_ONLY'}:
        from .grid_short_session import supervise as supervise_short_session
        if supervise_short_session(worker, client, run):
            return
    if run['status']=='POSITION_ONLY':
        with worker.database.connect() as db:
            db.execute("UPDATE neutral_grid_runs SET error_text=NULL WHERE id=%s AND status='POSITION_ONLY' AND retained_tp_mode NOT IN ('NATIVE_ERROR','PENDING')", (run['id'],))
        return
    from .grid_neutral_inventory import supervise as supervise_inventory
    if supervise_inventory(worker,client,run,orders,data):return
    if run['status']=='RUNNING':
        from .grid_pair_fees import guard_resting, repair_initial_openings
        if repair_initial_openings(worker,client,run,orders,opened):return
        if guard_resting(worker,client,run,orders,data['position'],opened):return
    if is_short(run['plan']) and run['status'] == 'RUNNING':
        from .grid_short_profit_exit import supervise as supervise_profit_exit
        if supervise_profit_exit(worker, client, run, orders, data):
            return
        from .grid_short_pause import supervise as supervise_sell_pause
        run = {**run, 'short_pause_origin': supervise_sell_pause(worker, client, run, orders, opened)}
        if any(o['pending_price'] is not None for o in orders):
            raise RuntimeError('We are waiting for confirmation of the SHORT price change. Resending is blocked.')
        # A confirmed fill's reduce-only response must not wait behind optional
        # reseeding, opening-budget work or repeated ladder amendments. Reuse
        # the normal native price/NET/TP/capacity checks; an infeasible close
        # still falls through to the existing layout/reconciliation workflow.
        from .grid_placement_priority import nearest_first
        pending_closes = nearest_first(
            [o for o in orders if o['kind']=='CELL' and o['side']=='Buy' and o['status']=='WAITING' and o.get('parent_id')],
            run['plan']['prices'][run['plan']['centerIndex']], closing_side='Buy')
        sent_close = False
        for close in pending_closes:
            try:
                send(worker,client,run,close)
            except NeutralFundsPending as exc:
                with worker.database.connect() as db:
                    db.execute("UPDATE neutral_grid_orders SET proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s AND status='WAITING'",
                               (Jsonb({'waitingReason':str(exc)}),close['id']))
            else:
                sent_close = True
        if sent_close:
            return
        from .grid_cycle_budget import supervise as supervise_cycle_budget
        from .grid_short_reseed import supervise as supervise_short_reseed
        if supervise_short_reseed(worker,client,run,orders,data,opened):return
        if supervise_cycle_budget(worker,client,run,orders,data):return
        from .grid_short_shift import apply_shift
        if apply_shift(worker, client, run, orders, data['position'], opened):
            return
    if run['status']=='RUNNING' and not any(o['status']=='WAITING' and o['kind']=='CELL' for o in orders):
        with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET error_text=NULL WHERE id=%s',(run['id'],))
        return
    admission=client.neutral_admission(run['symbol'])
    if admission.get('openingAllowed') is not True or admission.get('marginMode')!='ISOLATED_MARGIN':
        raise ValueError('The exchange did not confirm isolated, disabled auto-top-up or opening permission.')
    directional = is_short(run['plan'])
    if run['status']=='STARTING' and run['setup_phase'] != 'VERIFIED':
        if not setup(worker,client,run):return
        status = 'STARTING' if directional else 'RUNNING'
        with worker.database.connect() as db:
            activated=db.execute("UPDATE neutral_grid_runs SET status=%s,setup_phase='VERIFIED' WHERE id=%s AND status='STARTING' RETURNING id",(status,run['id'])).fetchone()
            if not activated:return
    fresh_admission=admission if run['status']!='STARTING' else client.neutral_admission(run['symbol'])
    if (fresh_admission.get('openingAllowed') is not True or fresh_admission.get('marginMode')!='ISOLATED_MARGIN'
            or number(fresh_admission.get('leverage'))!=number(run['plan']['leverage'])):
        raise ValueError('Fresh position conditions or leverage have changed. New cells have not been sent.')
    if directional and run['status'] == 'STARTING':
        start_short(worker, client, run, orders, data)
        return
    outside_close_only=False
    if not directional and data['rangeState']=='OUTSIDE':
        # price outside the saved range is a normal wait, not an error.
        # outside the range only orders that ADD exposure wait;
        # a paired close that reduces the current position is sent as usual (Demo first).
        signed=number(data['signedQuantity'])
        closes=[o for o in orders if o['status']=='WAITING' and o['kind']=='CELL'
                and outside_close_allowed(run,o,signed)]
        reason=OUTSIDE_WAIT_TEXT
        with worker.database.connect() as db:
            for o in orders:
                if (o['status']=='WAITING' and o['kind']=='CELL' and o not in closes
                        and (o.get('proof') or {}).get('waitingReason')!=reason):
                    db.execute("UPDATE neutral_grid_orders SET proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s AND status='WAITING'",
                               (Jsonb({'waitingReason':reason}),o['id']))
            db.execute('UPDATE neutral_grid_runs SET error_text=NULL WHERE id=%s AND error_text IS NOT NULL',(run['id'],))
        if not closes:
            return
        outside_close_only=True
    book=client.orderbook(run['symbol'],limit=1);bid=number(book['b'][0][0]);ask=number(book['a'][0][0])
    if not 0<bid<ask:raise ValueError('Order book is unconfirmed.')
    ids={str(o['exchange_order_id']) for o in orders if o['exchange_order_id']};links={o['order_link_id'] for o in orders}
    all_open=client.neutral_open_orders(run['symbol']).get('list')
    if not isinstance(all_open, list):
        raise ValueError('The exchange has not confirmed the list of open orders.')
    if any(str(o.get('orderId')) not in ids and o.get('orderLinkId') not in links for o in all_open):
        raise ValueError('A third-party order exists for this coin. New cell orders were not submitted.')
    waiting_reason=None
    from .grid_placement_priority import nearest_first
    waiting = nearest_first([o for o in orders if o['status']=='WAITING' and o['kind']=='CELL'],
                            run['plan']['prices'][run['plan']['centerIndex'] if directional else run['plan']['config']['cellsPerSide']],
                            closing_side='Buy' if directional else None)
    if outside_close_only:
        waiting=[o for o in waiting if outside_close_allowed(run,o,number(data['signedQuantity']))]
    from .grid_neutral_freeze import held as freeze_held
    from .grid_opening_freeze import WAIT_TEXT as FREEZE_TEXT
    def defer(o,reason):
        # Every skipped intent keeps a visible reason, so a long
        # fill-to-response delay is explained in the card and in the reports.
        if (o.get('proof') or {}).get('waitingReason')!=reason:
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s AND status='WAITING'",
                           (Jsonb({'waitingReason':reason}),o['id']))
    for o in waiting:
        if freeze_held(run,o):
            defer(o,FREEZE_TEXT);continue
        if directional and o['side']=='Sell' and run.get('cycle_risk_budget_enabled') and o['interval_index'] not in (run.get('cycle_risk_state') or {}).get('allowedIntervals',[]):
            defer(o,(run.get('cycle_risk_state') or {}).get('deferredReason') or 'Waiting for free room in the SHORT cycle budget.');continue
        if directional and o['side'] == 'Sell' and (run['short_pause_origin'] != 'NONE'
                or any(p['short_pause_cancel'] and p['status'] not in TERMINAL for p in orders)):
            defer(o,'SELL is paused: manual pause, streak pause or position protection.');continue
        if not directional and ((o['side']=='Buy' and number(o['price'])>=ask) or (o['side']=='Sell' and number(o['price'])<=bid)):
            passed=passed_close_price(run,o,number(data['signedQuantity']),bid,ask)
            if passed is None:
                defer(o,'The price is on the order\'s side: waiting until the order can rest as a PostOnly limit.');continue
            # the price already passed this close's
            # level in our favour; the whole close goes PostOnly next to the market instead
            # of waiting for the price to come back (which gives the profit back).
            with worker.database.connect() as db:
                db.execute("""UPDATE neutral_grid_orders SET price=%s,
                    proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s AND status='WAITING'""",
                    (passed,Jsonb({'passedLevelPrice':text(o['price']),'passedLevelRepricedTo':text(passed),
                                   'waitingReason':None}),o['id']))
            o={**o,'price':passed}
        try:
            send(worker,client,run,o,flat=flat)
        except NeutralFundsPending as exc:
            waiting_reason=str(exc)
            with worker.database.connect() as db:
                db.execute("UPDATE neutral_grid_orders SET proof=COALESCE(proof,'{}'::jsonb) || %s WHERE id=%s AND status='WAITING'",(Jsonb({'waitingReason':str(exc)}),o['id']))
            continue
    with worker.database.connect() as db:db.execute('UPDATE neutral_grid_runs SET error_text=%s WHERE id=%s',(waiting_reason,run['id']))


def restart_short(worker, run):
    if not entry_enabled(run) or not next_cycle_allowed(run):
        with worker.database.connect() as db:
            db.execute("""UPDATE neutral_grid_runs SET status='STOPPED',short_restart_requested=false,
                error_text=NULL WHERE id=%s AND status='RESTARTING'""", (run['id'],))
        return
    account = {**run, 'id': run['exchange_connection_id']}
    config = {**run['plan']['config'], '_reserveAllocationPolicy':(run['plan'].get('budgetSplit') or {}).get('allocationPolicy','UPFRONT_FULL_RESERVE_V1'), '_initialClosePolicy':run['plan'].get('initialClosePolicy','LEGACY'), '_pairClosePolicy':run['plan'].get('pairClosePolicy','LEGACY'), 'entryPrice': None, 'takeProfitPct': text(run['take_profit_pct']) if run['take_profit_pct'] is not None else None,
              '_tpReferencePolicy':run['plan'].get('tpReferencePolicy','LEGACY'),
              '_takeProfitReference':run['plan'].get('takeProfitReference','ENTRY'),
              '_budgetAllocation':run['plan'].get('budgetAllocation','LEGACY'),
              '_tpCellIncluded':run['plan']['config'].get('_tpCellIncluded',False),
              '_autoTpLayoutPolicy':run['plan'].get('autoTpLayoutPolicy','LEGACY'),
              'stopLossPct': text(run['stop_loss_pct']) if run['stop_loss_pct'] is not None else None,
              'autoMarginEnabled': run['auto_margin_enabled']}
    prepared = quote(worker, account, config, predecessor=run['id'])
    try:
        start(worker, account, prepared['quoteId'], predecessor=run['id'])
    finally:
        with worker.database.connect() as db:
            db.execute('DELETE FROM neutral_grid_quotes WHERE id=%s', (prepared['quoteId'],))


def monitor_once(worker, priority=()):
    with worker.database.connect() as db:
        active = db.execute("""SELECT n.id,n.symbol,n.exchange_connection_id,a.trading_mode FROM neutral_grid_runs n
            JOIN exchange_connections a ON a.id=n.exchange_connection_id
            WHERE n.status<>'STOPPED' ORDER BY n.created_at""").fetchall()
    hinted = set(priority or ())
    # Demo grids with a fresh fill go first (stable order otherwise).
    active = sorted(active, key=lambda r: not (r['trading_mode'] == 'DEMO'
                    and (str(r['exchange_connection_id']), r['symbol']) in hinted))
    for item in active:
        if item['trading_mode'] == 'DEMO':
            _tick_without_open_transaction(worker, item['id'])
            continue
        with worker.database.connect() as lock:
            if not lock.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) locked',(str(item['id']),)).fetchone()['locked']:continue
            _tick_run(worker, lock, item['id'])


def _tick_without_open_transaction(worker, run_id):
    """The run lock is a session lock on an autocommit connection, so no
    database transaction stays open while the exchange is being called."""
    connect = getattr(worker.database, 'autocommit_connect', None)
    if connect is None:  # test doubles without a server connection keep the transaction lock
        with worker.database.connect() as lock:
            if lock.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) locked',(str(run_id),)).fetchone()['locked']:
                _tick_run(worker, lock, run_id)
        return
    with connect() as lock:
        if not lock.execute('SELECT pg_try_advisory_lock(hashtext(%s)) locked',(str(run_id),)).fetchone()['locked']:
            return
        try:
            _tick_run(worker, lock, run_id)
        finally:
            lock.execute('SELECT pg_advisory_unlock(hashtext(%s))',(str(run_id),))


def _tick_run(worker, lock, run_id):
    run = lock.execute("""
        SELECT n.*,a.exchange,a.trading_mode,a.live_trading_enabled,a.verification_status FROM neutral_grid_runs n
        JOIN exchange_connections a ON a.id=n.exchange_connection_id
        WHERE n.id=%s AND n.status<>'STOPPED'
    """, (run_id,)).fetchone()
    if not run:
        return
    try:
        allowed(run)
        if run['status'] == 'RESTARTING':
            restart_short(worker, run)
            return
        with worker._client(str(run['user_id']),connection_id=str(run['exchange_connection_id'])) as client:
            client.assert_neutral_environment(run['trading_mode'])
            client._neutral_portfolio_reader=True
            tick(worker,client,run)
    except Exception as exc:
        with worker.database.connect() as db:
            # Unknown writes stay discoverable; read/visibility failures do not
            # terminalize the owner or authorize an automatic restart.
            explicit=getattr(exc,'rejected',False) or isinstance(exc,ValueError)
            if clock_wait(run,exc):
                # Binance refused the request time
                # (-1021) even after the clock resync. As a rejection it set ERROR and stopped
                # every later response order; the next tick resyncs and retries.
                explicit=False
            if ledger_wait(run,exc):
                # execution history that has not yet
                # caught up with the journal is a wait. ERROR would stop every later
                # retry, so one lagging read halted the grid for 22 hours.
                explicit=False
            if str(exc)!=(run.get('error_text') or ''):
                journal(db,run['id'],'TICK_ERROR',{'error':str(exc),'terminal':bool(explicit),'type':type(exc).__name__})
            db.execute("UPDATE neutral_grid_runs SET error_text=%s,status=CASE WHEN %s AND status NOT IN ('STOPPING','POSITION_ONLY','RESTARTING') THEN 'ERROR' ELSE status END,updated_at=now() WHERE id=%s AND status<>'STOPPED'",
                       (str(exc),explicit,run['id']))


BROKEN_TEXT='Emergency close: there was no position, but grid orders ended up on the wrong side of the price (BUY above the price or SELL below it). The grid is broken and was stopped at no cost to a position; start a new grid if needed.'
BROKEN_REASON='EMERGENCY_BROKEN_GRID'
BROKEN_CONFIRM_MINUTES=15


def wrong_side_orders(orders,mark):
    """in a healthy grid every BUY rests below the price and every SELL
    above it. Cell orders on the wrong side of the mark price."""
    return [o for o in orders if o.get('kind')=='CELL' and o['status'] in {'WAITING','OPEN'} and o.get('price') is not None
            and ((o['side']=='Buy' and number(o['price'])>mark) or (o['side']=='Sell' and number(o['price'])<mark))]


def broken_grid(worker,run,orders,data):
    """no position + any cell order on the wrong side of the price
    = broken grid. Seen continuously for BROKEN_CONFIRM_MINUTES -> emergency close with the
    reason kept (no position, so nothing is paid). Demo and Live."""
    if run['status']!='RUNNING':
        return False
    if number(data['signedQuantity'])!=ZERO or number(data.get('expectedQuantity') or 0)!=ZERO:
        wrong=[]
    else:
        mark=number(data.get('markPrice') or 0)
        wrong=wrong_side_orders(orders,mark) if mark>ZERO else []
    with worker.database.connect() as db:
        last=db.execute("""SELECT event_type, now()-created_at >= make_interval(mins=>%s) AS confirmed, created_at
            FROM neutral_grid_events WHERE run_id=%s AND event_type IN ('BROKEN_GRID_SEEN','BROKEN_GRID_CLEARED')
            ORDER BY id DESC LIMIT 1""",(BROKEN_CONFIRM_MINUTES,run['id'])).fetchone()
        seen=last is not None and last['event_type']=='BROKEN_GRID_SEEN'
        if not wrong:
            if seen:journal(db,run['id'],'BROKEN_GRID_CLEARED',{'markPrice':text(data.get('markPrice'))})
            return False
        details=[{'side':o['side'],'price':text(o['price']),'quantity':text(o['quantity']),'status':o['status']} for o in wrong]
        if not seen:
            journal(db,run['id'],'BROKEN_GRID_SEEN',{'markPrice':text(data['markPrice']),'wrongSide':details})
            return False
        if not last['confirmed']:
            return False
        trigger={'reason':BROKEN_REASON,'explanation':BROKEN_TEXT,'markPrice':text(data['markPrice']),
                 'seenSince':last['created_at'].isoformat(),'confirmMinutes':BROKEN_CONFIRM_MINUTES,'wrongSide':details}
        changed=db.execute("""UPDATE neutral_grid_runs SET status='STOPPING',exit_mode='CLOSE',stop_when_flat=false,
            short_restart_requested=false,protection_trigger=%s,updated_at=now() WHERE id=%s AND status='RUNNING' RETURNING id""",
            (Jsonb(trigger),run['id'])).fetchone()
        if changed:journal(db,run['id'],BROKEN_REASON,trigger)
    return bool(changed)


def clock_wait(run,exc):
    """Request-time refusal (Binance -1021, Bybit 10002) after the client's clock resync is
    a temporary connection fault: retried, not terminal. Demo and Live."""
    return getattr(exc,'ret_code',None) in (-1021,10002)


def ledger_wait(run,exc):
    """Execution-history/journal mismatch is retried, not terminal (Demo first)."""
    from .grid_ledger import LedgerError
    return isinstance(exc,LedgerError) and not getattr(exc,'rejected',False)  # Live as well


def monitor_forever(worker,poll_seconds):
    wake = getattr(worker, '_neutral_wakeup', None)
    while not worker._shutdown_event.is_set():
        hints = worker._take_neutral_hints() if hasattr(worker, '_take_neutral_hints') else ()
        if wake is not None:
            wake.clear()
        try:monitor_once(worker, hints)
        except Exception:pass
        if wake is not None:
            # A fill event wakes this thread at once; the interval stays the fallback.
            wake.wait(poll_seconds)
        else:
            worker._shutdown_event.wait(poll_seconds)


def get_state(database,account):
    allowed(account)
    with database.connect() as db:
        rows=db.execute("""SELECT n.*, s.settings AS short_session_settings, s.protection AS short_session_protection
            FROM neutral_grid_runs n LEFT JOIN short_grid_sessions s ON s.id=n.short_session_id
            WHERE n.user_id=%s AND n.exchange_connection_id=%s AND n.status<>'STOPPED' ORDER BY n.created_at""",
                        (account['user_id'],account['id'])).fetchall()
        items=[]
        for run in rows:
            orders=db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s ORDER BY interval_index,created_at',(run['id'],)).fetchall()
            margin = db.execute('''
                SELECT status,amount_usdt,facts->>'source' AS source FROM grid_auto_margin_transfers
                WHERE neutral_run_id=%s ORDER BY id DESC LIMIT 1
            ''',(run['id'],)).fetchone()
            items.append(dict(run={**run, 'auto_margin_transfer': margin},orders=orders))
        last_protected_stop = db.execute("""
            SELECT id,symbol,protection_trigger,short_cycle_closed_at,updated_at FROM neutral_grid_runs
            WHERE user_id=%s AND exchange_connection_id=%s AND status='STOPPED' AND protection_trigger IS NOT NULL
            ORDER BY updated_at DESC,id DESC LIMIT 1
        """, (account['user_id'],account['id'])).fetchone()
    return dict(runs=items,run=items[-1]['run'] if items else None,orders=items[-1]['orders'] if items else [],
                lastProtectionStop=last_protected_stop,liveEntryEnabled=entry_enabled(account))



def set_stop_when_flat(database, account, identity, enabled):
    allowed(account)
    with database.connect() as db:
        run = db.execute("""
            SELECT status,stop_when_flat FROM neutral_grid_runs
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s FOR UPDATE
        """, (identity, account['user_id'], account['id'])).fetchone()
        if not run:
            raise ValueError('Neutral Grid was not found on the account.')
        states = {'RUNNING'} if enabled else {'RUNNING', 'ERROR'}
        if run['status'] not in states:
            raise ValueError('The grid state has changed. Update your card.')
        if run['stop_when_flat'] != enabled:
            db.execute('UPDATE neutral_grid_runs SET stop_when_flat=%s WHERE id=%s', (enabled, identity))
            journal(db, identity, 'STOP_WHEN_FLAT_POLICY', {'enabled': enabled})
    return {'ok': True, 'stopWhenFlat': enabled}


def stop(database,account,identity,*,keep_position=False):
    return stop_runs(database, account, [identity], keep_position=keep_position)


def short_cycle_policy(database, account, identity, *, stop_after=None, restart=False):
    allowed(account)
    with database.connect() as db:
        run = db.execute("""SELECT * FROM neutral_grid_runs WHERE id=%s AND user_id=%s
            AND exchange_connection_id=%s AND plan->>'gridType'='SHORT' FOR UPDATE""",
            (identity, account['user_id'], account['id'])).fetchone()
        if not run:
            raise ValueError('SHORT Grid was not found on the account.')
        if restart:
            require_entry(account)
            if run['status'] not in {'RUNNING', 'POSITION_ONLY'} or not next_cycle_allowed(run):
                raise ValueError('The current stop or cycle limit is blocking re-entry.')
            db.execute("""UPDATE neutral_grid_runs SET status='STOPPING',exit_mode='CLOSE',stop_when_flat=false,
                short_restart_requested=true,error_text=NULL WHERE id=%s""", (identity,))
            journal(db, identity, 'MANUAL_RESTART_REQUEST', {})
        else:
            if run['status'] not in {'STARTING', 'RUNNING', 'STOPPING', 'RESTARTING'}:
                raise ValueError('The cycle has changed. Update the SHORT card.')
            db.execute('UPDATE neutral_grid_runs SET short_stop_after_cycle=%s WHERE id=%s', (stop_after, identity))
            journal(db, identity, 'STOP_AFTER_CYCLE_POLICY', {'enabled': stop_after})
    return {'ok': True}


def set_short_shift(database, account, identity, enabled):
    allowed(account)
    with database.connect() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(identity),))
        changed = db.execute("""UPDATE neutral_grid_runs SET plan=jsonb_set(plan,'{config,shiftEnabled}',%s)
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s AND status='RUNNING'
            AND plan->>'gridType'='SHORT'
            AND (NOT %s OR COALESCE(plan->'config'->>'closingStrategy','POSITION_AVERAGE')<>'SOURCE_PAIRS_V1') RETURNING id""", (Jsonb(enabled), identity, account['user_id'], account['id'], enabled)).fetchone()
        if not changed:
            raise ValueError('The SHORT state has changed. Update your card.')
        journal(db, identity, 'SHIFT_POLICY', {'enabled': enabled})
    return {'ok': True}


def stop_runs(database, account, identities, *, keep_position=False):
    allowed(account)
    mode = 'KEEP_POSITION' if keep_position else 'CLOSE'
    targets = sorted(set(identities))
    if not targets:
        raise ValueError('Select neutral grids to stop.')
    with database.connect() as db:
        runs = db.execute("""SELECT * FROM neutral_grid_runs
            WHERE id=ANY(%s::uuid[]) AND user_id=%s AND exchange_connection_id=%s
            ORDER BY id FOR UPDATE""", (targets, account['user_id'], account['id'])).fetchall()
        if len(runs) != len(targets):
            raise ValueError('Neutral Grid was not found on the account.')
        if any(run['status'] == 'STOPPING' and run['exit_mode'] != mode for run in runs):
            raise ValueError('The stop is already in progress. Wait for confirmation.')
        finished = {'STOPPING', 'STOPPED', 'POSITION_ONLY'} if keep_position else {'STOPPING', 'STOPPED'}
        for run in runs:
            if (keep_position and run['status'] in {'RUNNING','ERROR','STOPPING','POSITION_ONLY'}
                    and not run.get('cycle_native_tp_enabled')
                    and run.get('retained_tp_mode','SOFTWARE') == 'SOFTWARE'
                    and (run['take_profit_pct'] is not None
                         or (is_short(run['plan']) and run['plan'].get('automaticTakeProfitPrice') is not None))):
                # The user keeps an already configured TP when removing cells.
                # Activate native ownership atomically before software monitoring
                # can trigger, using the existing journaled residual supervisor.
                db.execute('UPDATE neutral_grid_runs SET cycle_native_tp_enabled=true WHERE id=%s', (run['id'],))
                journal(db,run['id'],'KEEP_POSITION_NATIVE_TP',{'takeProfitPct':text(run['take_profit_pct']) if run['take_profit_pct'] is not None else None})
            if run['status'] == 'STOPPED' and db.execute("""SELECT 1 FROM neutral_grid_runs
                WHERE short_previous_run_id=%s AND status<>'STOPPED'""", (run['id'],)).fetchone():
                raise ValueError('The next SHORT cycle has already begun. Update your card.')
            if run['status'] == 'RESTARTING':
                db.execute("UPDATE neutral_grid_runs SET status='STOPPED',short_restart_requested=false,error_text=NULL WHERE id=%s", (run['id'],))
                journal(db, run['id'], 'RESTART_CANCELLED', {})
            elif (run['status'] == 'STOPPING' and mode == 'CLOSE'
                  and (run['protection_trigger'] or {}).get('reason') == 'GRID_UPSIDE_PROTECTION'):
                db.execute("UPDATE neutral_grid_runs SET protection_trigger=NULL,short_restart_requested=false WHERE id=%s", (run['id'],))
                journal(db, run['id'], 'STOP_CLOSE_REQUEST', {'replaces': 'GRID_UPSIDE_PROTECTION'})
            elif run['status'] not in finished:
                db.execute("UPDATE neutral_grid_runs SET status='STOPPING',exit_mode=%s,stop_when_flat=false,short_restart_requested=false,error_text=NULL WHERE id=%s",
                           (mode, run['id']))
                journal(db, run['id'], 'STOP_KEEP_REQUEST' if keep_position else 'STOP_CLOSE_REQUEST', {})
    return dict(ok=True)
