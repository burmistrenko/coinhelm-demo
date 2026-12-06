"""Opt-in isolated Grid protection. Caller holds the existing run advisory lock.

Margin writes have no exchange idempotency key: persist intent first and never
replay an ambiguous request, even if the process died before sending HTTP.
"""
from decimal import Decimal, ROUND_UP, ROUND_DOWN
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from .exchange.bybit import account_margin_mode
from .grid_budget_margin import number, original_buy_intentions, remaining_intent
from .multi_grid import _free_usdt
from .grid_budget_rebalance import PENDING_BUYS
from .grid_position_risk import position_direction

ZERO = Decimal('0')
TRIGGER_PCT = Decimal('3')
PRECISION = Decimal('.0001')  # existing manual-add precision; also Bybit API limit


def liquidation_facts(position, *, allow_short=False):
    sides = ('Buy', 'Sell') if allow_short else ('Buy',)
    if not position or position.get('side') not in sides or str(position.get('positionIdx')) != '0':
        raise ValueError('You need a confirmed open position in One-way.')
    if position.get('positionStatus', 'Normal') != 'Normal':
        raise ValueError('The exchange is already performing liquidation or ADL.')
    mark, liq, size = (number(position.get(key)) for key in ('markPrice', 'liqPrice', 'size'))
    from .exchange.grid_margin import proven_zero_liquidation
    gap = position_direction(position['side']) * (mark - liq)
    if size <= ZERO or mark <= ZERO or gap <= ZERO or liq < ZERO or (liq == ZERO and not proven_zero_liquidation(position)):
        raise ValueError('No positive distance to liquidation has been confirmed.')
    return mark, liq, size, gap / mark * 100


def topup_quote(position, available, target_liq=None, *, allow_short=False):
    mark, liq, size, distance = liquidation_facts(position, allow_short=allow_short)
    direction = -position_direction(position['side'])
    if target_liq is None:
        if distance >= TRIGGER_PCT:
            return None
        target_liq = mark + (liq - mark) * 2
    target = number(target_liq)
    # First-order estimate, verified against the native snapshot after each write.
    required = max(ZERO, size * direction * (target - liq)).quantize(PRECISION, rounding=ROUND_UP)
    spendable = max(ZERO, Decimal(str(available))).quantize(PRECISION, rounding=ROUND_DOWN)
    if not spendable.is_finite():
        raise ValueError('Free USDT not confirmed.')
    return dict(mark=str(mark), liquidation=str(liq), size=str(size),
                distancePct=str(distance), targetLiquidation=format(target.normalize(), 'f'),
                requiredUsdt=str(required), amountUsdt=str(min(required, spendable)))


def _state(database, symbol, value):
    with database.connect() as db:
        db.execute('''UPDATE grid_run_symbols SET auto_margin_state=%s WHERE run_id=%s
                      AND symbol=%s AND cycle_number=%s AND auto_margin_revision=%s''',
                   (Jsonb(value), symbol['run_id'], symbol['symbol'], symbol['cycle_number'], symbol.get('auto_margin_revision',0)))
    symbol['auto_margin_state'] = value


def _fresh(client, symbol):
    rows = client.position(symbol['symbol']).get('list') or []
    return next((p for p in rows if p.get('symbol') == symbol['symbol'] and number(p['size']) > ZERO), None)


def _confirm_transfer(database, attempt, position):
    # HTTP acceptance is durable; only a changed native position releases the
    # operation. An identical/missing snapshot must retain ACCEPTED on restart.
    from .grid_progressive_reserve import POLICY as PROGRESSIVE,confirm_long
    if attempt['facts'].get('source')==PROGRESSIVE:return confirm_long(database,attempt,position)
    before = attempt['facts'].get('positionBefore', {})
    if not position or not any(str(position.get(k)) != str(before.get(k))
            for k in ('liqPrice','size','avgPrice','isolatedWallet','positionIM','updateTime','updatedTime')):
        return False
    with database.connect() as db:
        db.execute("UPDATE grid_auto_margin_transfers SET status='CONFIRMED',updated_at=now() WHERE id=%s",
                   (attempt['id'],))
    return True


def _reserve(database, symbol, position):
    """Keep existing pending BUY intentions and frozen taker fees funded.

    Exchange free balance already excludes native active-order collateral; only
    subtract the part of our saved BUY intentions not already reserved there.
    """
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with database.connect() as db:
        levels = db.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s', scope[:2]).fetchall()
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchall()
    if retained_policy(symbol):
        # A retained position has no future Grid BUY slots. Reserve only journaled
        # working BUYs; never resurrect the cancelled original grid intentions.
        active=[o for o in orders if o['side']=='Buy' and o['status'] in PENDING_BUYS]
        if any(not o.get('extra_buy_batch_id') for o in active):
            raise ValueError('There are still unconfirmed BUY orders of the old grid; reserve is not defined.')
        if any(o['status'] in {'SUBMISSION_UNCERTAIN','CANCEL_REQUESTED','BUY_TRAIL_CANCEL_REQUESTED'} for o in active):
            raise ValueError('Working BUY requires reconciliation; auto top-up is awaiting confirmation.')
        qty=sum((remaining_intent(symbol,o) for o in active),ZERO)
        pending=sum((remaining_intent(symbol,o)*number(o['price']) for o in active),ZERO)
        leverage=number(position['leverage'])
        if leverage<=ZERO or leverage!=number(symbol['leverage']):
            raise ValueError('The retained position\'s leverage is unconfirmed.')
        native=position.get('openOrderInitialMargin')
        reserved=number(native) if native not in (None,'') else ZERO
        fee=number(symbol['taker_fee_rate'])*(pending+(number(position['size'])+qty)*max(number(position['markPrice']),number(symbol['take_profit_price'])))
        return max(ZERO,pending/leverage-reserved)+fee
    if len(levels) != symbol['grid_count']+1:
        raise ValueError('BUY grid reserves are not confirmed.')
    pending, qty = original_buy_intentions(symbol, levels, orders)
    replaced = {str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
    paired = [o for o in orders if o['role']=='CELL_BUY' and o.get('paired_order_id')
              and o['status'] in PENDING_BUYS and str(o.get('id')) not in replaced]
    pending += sum((remaining_intent(symbol,o)*number(o['price']) for o in paired), ZERO)
    qty += sum((remaining_intent(symbol,o) for o in paired), ZERO)
    leverage = number(position['leverage'])
    if leverage <= ZERO or leverage != number(symbol['leverage']):
        raise ValueError('The position\'s leverage has changed; reserves require verification.')
    native = position.get('openOrderInitialMargin')
    # Bybit has no symbol order-IM field. Conservatively keep the full saved BUY
    # reserve in addition to wallet totalOrderIM rather than invent its allocation.
    already_reserved = number(native) if native not in (None, '') else ZERO
    fee = number(symbol['taker_fee_rate'])*(pending + (number(position['size'])+qty)*max(
        number(position['markPrice']), number(symbol['take_profit_price'])))
    return max(ZERO, pending/leverage-already_reserved)+fee


def retained_policy(symbol):
    return (symbol.get('status')=='POSITION_ONLY'
            and symbol.get('auto_margin_retained_generation') is not None
            and str(symbol['auto_margin_retained_generation'])==str(symbol.get('cycle_generation')))


def margin_lifecycle(symbol):
    # a symbol in ERROR may
    # still hold a position; its margin protection does not stop with the error.
    # margin protection follows the position in every situation, not
    # only while the grid trades. Any POSITION_ONLY with a position (activation blocked, position
    # kept by the user, cycle left with a remainder) keeps the same top-up rule (3% trigger).
    # Demo and Live: without this a coin could stay close to liquidation with no top-up.
    # A permission journaled for another cycle generation stays blocked (explicit mismatch).
    if symbol.get('status') in {'POSITION_ONLY', 'ENTERING'} and symbol.get('_blocked_activation_protection'):
        kept = symbol.get('auto_margin_retained_generation')
        return kept is None or str(kept) == str(symbol.get('cycle_generation'))
    return (retained_policy(symbol) or symbol.get('status') in {'RUNNING', 'ERROR'} or
            (symbol.get('status') == 'RESTARTING' and
             symbol.get('close_method') == 'GRID_DOWNSIDE_PROTECTION'))


def _supervise(database, client, symbol, position):
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    previous = symbol.get('auto_margin_state') or {}
    with database.connect() as db:
        attempt = db.execute('''SELECT * FROM grid_auto_margin_transfers WHERE run_id=%s
            AND symbol=%s AND cycle_number=%s ORDER BY id DESC LIMIT 1''', scope).fetchone()
    from .grid_progressive_reserve import POLICY as PROGRESSIVE,enabled as progressive
    if attempt and attempt.get('facts',{}).get('source')==PROGRESSIVE and attempt['status'] in {'SUBMITTING','UNCERTAIN','ACCEPTED'}:
        if not _confirm_transfer(database,attempt,position):return position
        attempt={**attempt,'status':'CONFIRMED'}
    if progressive(symbol) and symbol.get('status') in {'STARTING','ENTERING','RUNNING'}:return position
    if attempt and attempt['status'] in {'SUBMITTING','UNCERTAIN'}:
        _state(database, symbol, {**previous, 'status':'UNCERTAIN',
               'message':'The response to the top-up has not been confirmed - reconciliation is required; resubmission blocked.'})
        return position
    if attempt and attempt['status'] == 'ACCEPTED':
        position = _fresh(client, symbol)
        if not position:
            _state(database, symbol, {**previous,'status':'VERIFYING','message':'Margin top-up accepted; awaiting position data.'})
            return position
        if not _confirm_transfer(database, attempt, position):
            _state(database, symbol, {**previous,'status':'VERIFYING','message':'Margin top-up accepted; the exchange has not yet updated the liquidation price.'})
            return position
        # Continue to the frozen percentage, even after a partial top-up.
    from .grid_sell_reseed import pending_account as reseed_pending
    if reseed_pending(database, symbol):
        _state(database, symbol, {**previous, 'status':'BLOCKED',
               'message':'Auto-top-up is awaiting margin return reconciliation.'})
        return position  # A non-idempotent collateral return must reconcile first.
    if not symbol.get('auto_margin_enabled') or symbol.get('_auto_margin_spend_allowed') is False:
        if attempt and (attempt['status'] == 'ACCEPTED' or
                        (attempt['status'] == 'CONFIRMED' and previous.get('status') == 'VERIFYING')):
            _, _, _, distance = liquidation_facts(position)
            protective = attempt['facts'].get('source') == 'OPENING_FREEZE'
            _state(database,symbol,{**previous,'status':'PAUSED','actualDistancePct':str(distance),
                   'message':(f"Position protection: {attempt['amount_usdt']:f} USDT of the grid budget added to margin · margin {distance:.2f}%."
                              if protective else f'top-up confirmed. Auto top-up is disabled · reserve {distance:.2f}%.')})
        return position
    retained=retained_policy(symbol)
    if retained:
        # Serialize with the existing account operation journals before another
        # non-idempotent collateral write. Accepted own attempts were reconciled above.
        from .grid_operations import grid_operations
        with database.connect() as db:
            run=db.execute('SELECT user_id,exchange_connection_id,status FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        if not run or run['status']!='RUNNING' or grid_operations(database,str(run['user_id']),str(run['exchange_connection_id'])):
            _state(database,symbol,{**previous,'status':'BLOCKED','message':'Auto top-up is waiting for another account transaction to complete.'})
            return position
    mark, liq, size, distance = liquidation_facts(position)
    target_pct = previous.get('targetDistancePct') if previous.get('status') not in {'DONE','IDLE'} else None
    trigger=TRIGGER_PCT
    # Retained positions use the ordinary trigger/doubling engine. A frozen
    # target >=6 can only come from the superseded fixed-6 retained rule.
    # Unknown/accepted transfers were reconciled above; never replay them.
    if retained and target_pct is not None and number(target_pct)>=Decimal('6'):
        target_pct=None
    target = mark*(1-number(target_pct)/100) if target_pct is not None else None
    if target_pct is not None and distance >= number(target_pct):
        _state(database, symbol, {**previous,'status':'DONE', 'targetLiquidation':str(target), 'actualDistancePct':str(distance),
               'message':f'The target is confirmed by the exchange · buffer {distance:.2f}%.'})
        return position
    if target is None and distance >= trigger:
        message=f'Waiting for distance to liquidation below {trigger}%.'
        if previous.get('status') not in {'IDLE','DONE'} or (previous.get('status')=='IDLE' and previous.get('message')!=message):
            _state(database, symbol, {'status':'IDLE','message':message})
        return position
    mode = (client.symbol_margin_mode(symbol['symbol']) if getattr(client,'exchange','')=='BINANCE'
            else account_margin_mode(client.account_info()))
    if mode != 'ISOLATED_MARGIN':
        raise ValueError('Auto-top-up is available only for isolated.')
    wallet = client.wallet_balance()
    # Binance's adapter marks the envelope; test doubles must do so as well.
    available = _free_usdt(wallet, mode)
    if available is None:
        raise ValueError('The exchange has not confirmed free USDT.')
    spendable = max(ZERO, available-_reserve(database, symbol, position))
    quote = topup_quote(position, spendable, target)
    frozen = {**quote, 'triggerMark': previous.get('triggerMark', quote['mark']) if target is not None else quote['mark'],
              'targetDistancePct':str(target_pct) if target_pct is not None else str(distance*2)}
    if number(quote['amountUsdt']) <= ZERO:
        _state(database, symbol, {**frozen,'status':'NO_FUNDS',
               'message':'No USDT remains available after BUY and fee reserves; the target has not yet been reached.'})
        return position
    fresh = _fresh(client, symbol)
    if not fresh or any(str(fresh.get(k)) != str(position.get(k))
                        for k in ('size','avgPrice','liqPrice','leverage','side','positionIdx')):
        _state(database, symbol, {**frozen,'status':'BLOCKED',
               'message':'Position changed before top-up; We repeat the calculation using fresh data.'})
        return fresh or position
    position = fresh
    quote['positionBefore'] = {k:position.get(k) for k in (
        'liqPrice','size','avgPrice','isolatedWallet','positionIM','updateTime','updatedTime')}
    # Rejected requests may be reconsidered only when the quote/native facts change.
    if attempt and attempt['status']=='REJECTED' and attempt['facts']==quote:
        _state(database, symbol, {**frozen,'status':'BLOCKED','message':'The exchange rejected the margin top-up. Waiting for funds or the position to change.'})
        return position
    with database.connect() as db:
        run_scope = db.execute('SELECT exchange_connection_id,trading_mode FROM grid_runs WHERE id=%s',
                               (symbol['run_id'],)).fetchone()
        if run_scope and run_scope['trading_mode'] == 'DEMO':
            account_id = run_scope['exchange_connection_id']
            db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(account_id),))
            if db.execute("""
                SELECT 1 FROM grid_auto_margin_transfers m
                JOIN neutral_grid_runs n ON n.id=m.neutral_run_id
                WHERE n.exchange_connection_id=%s AND m.status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')
            """, (account_id,)).fetchone():
                return position
        # Serialize a short intent claim with the switch; never hold a row lock
        # over HTTP. An already committed intent is an initiated transfer.
        policy = db.execute("""SELECT auto_margin_enabled,auto_margin_revision,status,close_method,cycle_generation,auto_margin_retained_generation
            FROM grid_run_symbols WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            FOR UPDATE""", scope).fetchone()
        if (not policy or not policy['auto_margin_enabled']
                or not margin_lifecycle({**policy, '_blocked_activation_protection': symbol.get('_blocked_activation_protection')})
                or policy['auto_margin_revision'] != symbol.get('auto_margin_revision',0)):
            return position
        if retained:
            native_authority=db.execute('''SELECT r.status,r.trading_mode,e.live_trading_enabled
                FROM grid_runs r JOIN exchange_connections e ON e.id=r.exchange_connection_id
                WHERE r.id=%s''',(symbol['run_id'],)).fetchone()
            if (not native_authority or native_authority['status']!='RUNNING'
                    or (native_authority['trading_mode']=='LIVE' and not native_authority['live_trading_enabled'])):
                return position
        claimed = db.execute('''INSERT INTO grid_auto_margin_transfers
            (run_id,symbol,cycle_number,status,amount_usdt,facts)
            VALUES (%s,%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
            (*scope,quote['amountUsdt'],Jsonb(quote))).fetchone()
        if claimed:
            db.execute('''UPDATE grid_run_symbols SET auto_margin_state=%s
                WHERE run_id=%s AND symbol=%s AND cycle_number=%s''',
                (Jsonb({**frozen,'status':'VERIFYING','message':'We replenish the margin; We are waiting for confirmation from the exchange.'}),*scope))
    if not claimed:
        return position
    symbol['auto_margin_state']={**frozen,'status':'VERIFYING'}
    try:
        client.add_margin(symbol['symbol'], quote['amountUsdt'])
    except Exception as exc:
        status = 'REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN'
        with database.connect() as db:
            db.execute('UPDATE grid_auto_margin_transfers SET status=%s,error_text=%s,updated_at=now() WHERE id=%s',
                       (status,str(exc),claimed['id']))
        _state(database,symbol,{**frozen,'status':'BLOCKED' if status=='REJECTED' else status,
               'message':f'top-up {status}: {exc}'})
        return position
    with database.connect() as db:
        db.execute("UPDATE grid_auto_margin_transfers SET status='ACCEPTED',updated_at=now() WHERE id=%s", (claimed['id'],))
    _state(database,symbol,{**frozen,'status':'VERIFYING',
           'message':f"Added {quote['amountUsdt']} USDT; checking the updated liquidation price."})
    # Confirm from the fresh read already required after the send, before slow
    # unrelated Grid history/price work. Never send a second transfer here.
    fresh = _fresh(client, symbol)
    if _confirm_transfer(database, dict(id=claimed['id'], facts=quote), fresh):
        _, _, _, distance = liquidation_facts(fresh)
        reached = distance >= number(frozen['targetDistancePct'])
        _state(database, symbol, {**frozen, 'status':'DONE' if reached else 'CONFIRMED',
            'actualDistancePct':str(distance),
            'message':(f'The target is confirmed by the exchange · buffer {distance:.2f}%.' if reached else
                       f'Top-up confirmed by the exchange · distance to liquidation {distance:.2f}%. The target will be recalculated during the next check.')})
    return fresh or position


GUARD_VERSION = 'margin-lifecycle-20261105-r2'


def _observation(database, symbol, status, message):
    value = dict(status=status, message=message, checkedAt=datetime.now(timezone.utc).isoformat(),
                 workerVersion=GUARD_VERSION, cycleGeneration=str(symbol.get('cycle_generation')),
                 policyRevision=symbol.get('auto_margin_revision', 0))
    with database.connect() as db:
        db.execute('''UPDATE grid_run_symbols SET auto_margin_observation=%s
            WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND auto_margin_revision=%s
              AND cycle_generation=%s''', (Jsonb(value), symbol['run_id'], symbol['symbol'],
            symbol['cycle_number'], symbol.get('auto_margin_revision', 0), symbol.get('cycle_generation')))
    symbol['auto_margin_observation'] = value


def supervise_auto_margin(database, client, symbol, position):
    if not symbol.get('auto_margin_enabled') and not symbol.get('auto_margin_state'):
        return position
    if not margin_lifecycle(symbol):
        if symbol.get('auto_margin_enabled'):
            _observation(database, symbol, 'BLOCKED', 'Auto margin is not working: its authorization does not match the position state or cycle.')
        return position
    if not position:
        _observation(database, symbol, 'BLOCKED', 'Automargin does not work: there is no confirmed snapshot of the position.')
        return position
    _observation(database, symbol, 'CHECKING', 'We check the buffer and the possibility of top-up.')
    try:
        result = _supervise(database, client, symbol, position)
    except Exception as exc:
        previous = symbol.get('auto_margin_state') or {}
        _state(database,symbol,{**previous,'status':'BLOCKED','message':str(exc)})
        result = position
    state = symbol.get('auto_margin_state') or {}
    if not symbol.get('auto_margin_enabled'):
        status, message = 'OFF', 'Auto top up is disabled.'
    elif symbol.get('_auto_margin_spend_allowed') is False:
        status, message = 'BLOCKED', 'Automargin does not work: Live trading is disabled for the account.'
    elif state.get('status') in {'BLOCKED','NO_FUNDS','UNCERTAIN','VERIFYING','CONFIRMED','PAUSED'}:
        status, message = state['status'], state.get('message', 'Protection confirmation is required.')
    else:
        try:
            distance = liquidation_facts(result)[3]
            status, message = 'ACTIVE', f'The bot checked the auto margin · current buffer {distance:.2f}%. The top-up threshold is below 3%.'
        except (ValueError, TypeError, ArithmeticError) as exc:
            status, message = 'BLOCKED', f'Current distance to liquidation is not confirmed: {exc}'
    _observation(database, symbol, status, message)
    return result
