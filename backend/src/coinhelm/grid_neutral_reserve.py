"""Neutral liquidation reserve before the ladder.

Same rule as LONG/SHORT (grid_reserve_first): reserve the liquidation edge first,
then size the ladder from the remaining budget. Neutral starts flat, so the reserve
is computed for the worse side (all BUYs below, or all SELLs above, filled from flat)
and is moved into the position margin once per position episode: each time the net
position opens from zero. The opening freeze and its step 4 stay a second line.
"""
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN
from psycopg.types.json import Jsonb

POLICY = 'NEUTRAL_RESERVE_FIRST_V1'
SOURCE = 'NEUTRAL_RESERVE'
RETRY_MS = 60_000
WAIT_POSITION = 'The liquidation reserve waits for a position: it moves into the margin as soon as one opens.'


def enabled(plan):
    return (plan or {}).get('liquidationReservePolicy') == POLICY


def reserve_unit(exchange, prices, cells, leverage, fee, tick, rate):
    from .grid_reserve_first import projection
    buy = projection(exchange, 'Buy', prices[cells - 1], 1, list(reversed(prices[:cells - 1])),
                     leverage, fee, tick, rate, allow_empty=True)
    sell = projection(exchange, 'Sell', prices[cells + 1], 1, prices[cells + 2:],
                      leverage, fee, tick, rate, allow_empty=True)
    return max(buy, sell)


def size(client, plan, instrument):
    """Largest lot with ladder capital + reserve within the budget; never above the plain lot."""
    from .trading_budget import amount, grid_capital
    from .exchange.grid_budget import maintenance_bound
    from .grid_auto_margin import TRIGGER_PCT, PRECISION
    prices = [amount(p) for p in plan['prices']]
    cells = plan['config']['cellsPerSide']
    budget, leverage = amount(plan['budget']), amount(plan['leverage'])
    maker, taker = amount(plan['makerFeeRate']), amount(plan['takerFeeRate'])
    tick = amount(instrument['priceFilter']['tickSize'])
    step = amount(instrument['lotSizeFilter']['qtyStep'])
    upper = amount(plan['quantity'])
    maximum = upper * cells * max(prices) * (1 + TRIGGER_PCT / 100)
    rate = maintenance_bound(client, plan['symbol'], instrument, maximum, leverage)
    unit = reserve_unit(client.exchange, prices, cells, leverage, max(maker, taker), tick, rate)
    per = grid_capital(sum(prices[1:], Decimal(0)), leverage, maker, taker)
    qty = min(upper, (budget / (per + unit) / step).to_integral_value(rounding=ROUND_DOWN) * step)
    if qty <= 0:
        raise ValueError('After the liquidation reserve the budget does not cover the Neutral grid.')
    reserve = (qty * unit).quantize(PRECISION, rounding=ROUND_CEILING)
    buys, sells = prices[:cells], prices[cells + 1:]
    estimate = lambda side, levels, extra: liquidation_estimate(side, qty, levels, leverage, rate, extra, tick)
    return qty, dict(policy=POLICY, reserveUnit=str(unit), liquidationReserveUsdt=str(reserve),
                     liquidationIfAllBuys=str(estimate('Buy', buys, reserve)),
                     liquidationIfAllSells=str(estimate('Sell', sells, reserve)),
                     liquidationIfAllBuysNoReserve=str(estimate('Buy', buys, Decimal(0))),
                     liquidationIfAllSellsNoReserve=str(estimate('Sell', sells, Decimal(0))),
                     edgeBuyPrice=str(min(buys)), edgeSellPrice=str(max(sells)),
                     gridCapitalUsdt=str((qty * per).quantize(PRECISION, rounding=ROUND_CEILING)),
                     edgePct=str(TRIGGER_PCT), nativeMaintenanceRateBound=str(rate),
                     lotWithoutReserve=str(upper), basis='WORST_SIDE_ALL_OPENINGS_FROM_FLAT')


def liquidation_estimate(side, qty, levels, leverage, rate, extra, tick):
    """Isolated linear estimate after every opening of one side filled (display only):
    initial margin of the filled cells plus the reserve, maintenance at `rate`."""
    size = qty * len(levels)
    cost = qty * sum(levels, Decimal(0))
    margin = cost / leverage + extra
    if side == 'Buy':
        value = (cost - margin) / (size * (1 - rate))
        return max(Decimal(0), (value / tick).to_integral_value(rounding=ROUND_CEILING) * tick)
    value = (cost + margin) / (size * (1 + rate))
    return (value / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def _state(plan):
    return dict((plan.get('liquidationReserve') or {}).get('state') or {})


def _save(db, run, state):
    db.execute("UPDATE neutral_grid_runs SET plan=jsonb_set(plan,'{liquidationReserve,state}',%s) WHERE id=%s",
               (Jsonb(state), run['id']))
    plan = {**run['plan'], 'liquidationReserve': {**(run['plan'].get('liquidationReserve') or {}), 'state': state}}
    return {**run, 'plan': plan}


def supervise(worker, client, run, orders, data):
    """Move the planned reserve into the position margin once per position episode."""
    import time
    from .grid_neutral import journal
    plan = run['plan']
    if not enabled(plan) or run['status'] != 'RUNNING':
        return run
    state = _state(plan)
    signed = Decimal(str(data['signedQuantity']))
    database = worker.database
    if signed == 0:
        if state.get('deposited') or state.get('message') != WAIT_POSITION:
            with database.connect() as db:
                ended = bool(state.get('deposited'))
                state = {**state, 'deposited': False, 'message': WAIT_POSITION,
                         'episode': int(state.get('episode', 0)) + (1 if ended else 0)}
                run = _save(db, run, state)
                if ended:
                    journal(db, run['id'], 'NEUTRAL_RESERVE_EPISODE_END', {'episode': state['episode']})
        return run
    from .grid_neutral_auto_margin import PENDING, _attempt, _submit, position_key
    last = _attempt(database, run['id'])
    if last and last['status'] in PENDING:
        return run  # The auto-margin reconciler owns an unproved transfer.
    if state.get('deposited'):
        if (last and str(last['id']) == str(state.get('transferId')) and last['status'] == 'REJECTED'
                and time.time() * 1000 >= state.get('sentMs', 0) + RETRY_MS):
            with database.connect() as db:
                run = _save(db, run, {**state, 'deposited': False,
                                      'message': 'The exchange rejected the reserve transfer; will retry.'})
        return run
    from .exchange.grid_margin import neutral_margin_collateral
    from .grid_auto_margin import liquidation_facts
    from .grid_neutral_portfolio import spendable
    from .grid_operations import grid_operations
    from .multi_grid import _native_free_usdt
    reserve = Decimal(plan['liquidationReserve']['liquidationReserveUsdt'])
    with database.connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(run['exchange_connection_id']),))
        if grid_operations(database, str(run['user_id']), str(run['exchange_connection_id'])):
            return run
        admission = client.neutral_admission(run['symbol'])
        rows = client.neutral_position(run['symbol']).get('list') or []
        available = spendable(database, run['exchange_connection_id'],
                              _native_free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'),
                              exclude_run=run['id'], ordinary=True, client=client)
        amount = min(reserve, available).quantize(Decimal('0.0001'), rounding=ROUND_DOWN)
        reason = None
        if admission.get('marginMode') != 'ISOLATED_MARGIN':
            reason = 'The reserve is moved into the margin only for Isolated.'
        elif (len(rows) != 1 or rows[0].get('symbol') != run['symbol']
              or Decimal(str(rows[0].get('size') or '0')) == 0):
            reason = 'The position is not confirmed by the exchange; the reserve waits.'
        elif amount < 1:
            reason = 'No free USDT for the liquidation reserve; waiting.'
        current = db.execute('SELECT status,plan FROM neutral_grid_runs WHERE id=%s FOR UPDATE', (run['id'],)).fetchone()
        if not current or current['status'] != 'RUNNING' or _state(current['plan']).get('deposited'):
            return run
        if reason:
            if state.get('message') != reason:
                run = _save(db, run, {**state, 'message': reason})
            return run
        fresh = rows[0]
        _, liq, _, distance = liquidation_facts(fresh, allow_short=True)
        facts = {'source': SOURCE, 'episode': int(state.get('episode', 0)), 'positionKey': position_key(fresh, orders),
                 'liquidation': str(liq), 'distancePct': str(distance), 'direction': 1 if fresh['side'] == 'Sell' else -1,
                 'collateralBefore': str(neutral_margin_collateral(run['exchange'], fresh)),
                 'revision': run['auto_margin_revision'], 'reserveUsdt': str(reserve), 'availableUsdt': str(available)}
        claimed = db.execute("""INSERT INTO grid_auto_margin_transfers(neutral_run_id,symbol,status,amount_usdt,facts)
            VALUES (%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                             (run['id'], run['symbol'], amount, Jsonb(facts))).fetchone()
        if not claimed:
            return run
        run = _save(db, run, {**state, 'deposited': True, 'side': fresh['side'], 'transferId': claimed['id'],
                              'amountUsdt': str(amount), 'sentMs': int(time.time() * 1000),
                              'message': f'Liquidation reserve moved into the position margin: {amount.normalize():f} USDT.'})
        journal(db, run['id'], 'NEUTRAL_RESERVE_SEND', {'amountUsdt': str(amount), 'reserveUsdt': str(reserve),
                'availableUsdt': str(available), 'distancePct': str(distance), 'episode': facts['episode']})
    _submit(database, client, run, claimed['id'], format(amount, 'f'), {})
    return run
