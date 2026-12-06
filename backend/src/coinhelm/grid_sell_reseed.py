"""Restore one ordinary SELL cell using proven cycle capital, never TP inventory.

Caller holds the run lock. Margin and FOK sends are persisted BEFORE HTTP and
never replayed. Normal source-owned SELL reconciliation handles a bought cell.
"""
import uuid
import hashlib
import json
from decimal import Decimal, ROUND_UP

from psycopg.types.json import Jsonb

from .grid_adaptive_ladder import step_size
from .grid_budget_margin import original_buy_intentions, remaining_intent
from .grid_budget_rebalance import PENDING_BUYS, rebalance_budget_margin, fingerprint
from .grid_geometry import buy_count, inventory_cap
from .grid_ledger import number
from .grid_automation import supplementary_entry_allowed
from .grid_buy_pause import exact_buy_fact
from .multi_grid import _close_floor, _snap_up

from .grid_flexible_cash import available_usdt, budget_position, margin_mode

ZERO = Decimal('0')
TERMINAL = ('DONE', 'CANCELLED', 'ABORTED')
SELL_PENDING = ('SUBMITTED', 'NEW', 'PARTIALLY_FILLED', 'WAITING_POST_ONLY',
                'SUBMISSION_UNCERTAIN', 'CANCEL_REQUESTED', 'BUY_TRAIL_CANCEL_REQUESTED')


def enabled(client, symbol):
    if symbol.get('sell_strategy') == 'SOURCE_PAIRS_V1':
        return getattr(client, 'exchange', '') in {'BINANCE','BYBIT'} and symbol.get('partial_buy_sells_enabled') is True
    return (getattr(client, 'exchange', '') in {'BINANCE','BYBIT'}
            and symbol.get('adaptive_ladder_enabled')
            and symbol.get('average_sell_basis_enabled')
            and symbol.get('partial_buy_sells_enabled')
            and symbol.get('sell_strategy') == 'POSITION_AVERAGE')


def pending(database, symbol):
    if not symbol.get('adaptive_ladder_enabled') and symbol.get('sell_strategy') != 'SOURCE_PAIRS_V1':
        return False
    with database.connect() as c:
        return bool(c.execute("""SELECT 1 FROM grid_sell_reseeds WHERE run_id=%s
            AND symbol=%s AND cycle_number=%s AND status NOT IN ('DONE','CANCELLED','ABORTED') LIMIT 1""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchone())



def pending_account(database, symbol):
    with database.connect() as c:
        if c.execute("""SELECT 1 FROM grid_extra_buy_batches j
            JOIN grid_runs owner ON owner.id=j.run_id JOIN grid_runs current_run ON current_run.id=%s
            WHERE owner.exchange_connection_id=current_run.exchange_connection_id
            AND j.status NOT IN ('QUOTED','DONE','ABORTED') LIMIT 1""", (symbol['run_id'],)).fetchone():
            return True
        return bool(c.execute("""SELECT 1 FROM grid_sell_reseeds j
            JOIN grid_runs owner ON owner.id=j.run_id JOIN grid_runs current_run ON current_run.id=%s
            WHERE owner.exchange_connection_id=current_run.exchange_connection_id
              AND j.status NOT IN ('DONE','CANCELLED','ABORTED') LIMIT 1""", (symbol['run_id'],)).fetchone())


def state(database, symbol, status, message):
    with database.connect() as c:
        c.execute('UPDATE grid_run_symbols SET sell_reseed_state=%s WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                  (Jsonb(dict(status=status, message=message)), symbol['run_id'], symbol['symbol'], symbol['cycle_number']))


def quote(symbol, position, levels, orders, native, proof, book, tick, available):
    qty = number(symbol['quantity_per_cell'], 'cell')
    size = number(position['size'], 'size')
    reserve = number(symbol['initial_tp_reserve_quantity'], 'TP reserve')
    if (symbol['status'] != 'RUNNING' or symbol.get('buy_paused') or qty <= ZERO
            or reserve <= ZERO or size != reserve or position.get('side') != 'Buy'
            or str(position.get('positionIdx')) != '0'):
        raise ValueError('Restoration of SELL awaits only the TP reserve and an authorized BUY.')
    if any(o['role'] == 'CELL_SELL' and o['status'] in SELL_PENDING for o in orders):
        raise ValueError('A regular SELL already exists or is awaiting confirmation.')
    owned = {str(o['exchange_order_id']): o for o in orders if o.get('exchange_order_id')}
    sells = []
    for fact in native:
        own = owned.get(str(fact['orderId']))
        if (not own or fact.get('orderLinkId') != own['order_link_id'] or fact.get('side') != own['side']):
            raise ValueError('The open order is not confirmed as belonging to Grid.')
        if fact['side'] == 'Buy' and (
                own['role'] != 'CELL_BUY' or fact.get('reduceOnly') is not False
                or fact.get('timeInForce') not in {'GTX', 'PostOnly'}
                or number(fact['price'], 'native BUY') != number(own['price'], 'saved BUY')
                or number(fact.get('leavesQty'), 'native BUY quantity') != remaining_intent(symbol, own)):
            raise ValueError('The price or volume of the pending BUY has changed; reconciliation is needed.')
        if fact['side'] == 'Sell':
            sells.append(fact)
            if (own['role'] != 'FINAL_CLOSE' or fact.get('reduceOnly') is not True
                    or fact.get('timeInForce') not in {'GTX', 'PostOnly'}
                    or number(fact['price'], 'TP price') != number(symbol['take_profit_price'], 'TP')
                    or number(fact.get('leavesQty'), 'TP quantity') != reserve):
                raise ValueError('A separate full TP is not confirmed by the exchange.')
    if len(sells) != 1:
        raise ValueError('Exactly one confirmed TP is required.')
    _, original = original_buy_intentions(symbol, levels, orders)
    replaced = {str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
    paired = sum((remaining_intent(symbol, o) for o in orders if o['role'] == 'CELL_BUY'
                  and o.get('paired_order_id') and o['status'] in PENDING_BUYS
                  and str(o['id']) not in replaced), ZERO)
    pending_qty = original + paired
    cap = inventory_cap(symbol)
    if pending_qty > qty * buy_count(symbol) or size + pending_qty + qty > cap:
        raise ValueError('There is no free space in the coin limit for the SELL cell.')
    bid = number(book['b'][0][0], 'bid'); ask = number(book['a'][0][0], 'ask')
    if not ZERO < bid < ask or number(book['a'][0][1], 'ask depth') < qty:
        raise ValueError('There is no full cell volume for a confirmed ask.')
    step = step_size(levels)
    avg = (number(position['avgPrice'], 'average') * size + ask * qty) / (size + qty)
    from .grid_replenishment import closing_target, opening_room
    if not opening_room(ask, [fact['price'] for fact in native if fact['side'] == 'Buy'], step, direction=1):
        raise ValueError('An ordinary BUY is already near the market; no additional opening is needed.')
    response = closing_target(ask, avg, qty, step, symbol['min_net_profit_usdt'],
        symbol['maker_fee_rate'], symbol['taker_fee_rate'], tick, direction=1,
        paired=symbol.get('sell_strategy') == 'SOURCE_PAIRS_V1')
    from .grid_pair_step import enabled as source_step_enabled, quoted
    if source_step_enabled(symbol):
        response = quoted(ask, symbol['geometry_parameters']['stepPct'], tick, qty,
            symbol['maker_fee_rate'], symbol['taker_fee_rate'], symbol['min_net_profit_usdt'], direction=1)
    if response >= number(symbol['take_profit_price'], 'TP'):
        raise ValueError('There is no place below TP for SELL with a step and minimum NET.')
    leverage = number(symbol['leverage'], 'leverage')
    if leverage <= ZERO or number(position['leverage'], 'native leverage') != leverage:
        raise ValueError('Leverage not confirmed.')
    opening_fee = qty * ask * number(symbol['taker_fee_rate'], 'taker')
    cost = qty * ask / leverage + opening_fee
    wallet = number(proof['wallet'], 'wallet')
    capital = number(proof['capital'], 'capital') + max(ZERO, Decimal(proof['actual_net']))
    headroom = capital - wallet - number(proof['buy_reserve'], 'BUY reserve') - number(proof['fee_reserve'], 'fees')
    release = max(ZERO, cost - headroom).quantize(Decimal('.0001'), rounding=ROUND_UP)
    pnl = Decimal(str(position['unrealisedPnl']))
    after_wallet = wallet - release
    # Reuse the previous restoration solvency check; the returned collateral
    # is only working capital for this purchase, never an extra budget.
    if (after_wallet < number(position['positionInitialMargin'], 'position margin') + max(ZERO, -pnl)
            or after_wallet + qty * ask / leverage + pnl - opening_fee < (size + qty) * max(ask, number(position['markPrice'], 'Mark')) / leverage):
        raise ValueError('Returning budget funds or making the additional buy would leave insufficient position margin.')
    if after_wallet + cost + number(proof['buy_reserve'], 'BUY reserve') + number(proof['fee_reserve'], 'fees') > capital:
        raise ValueError('The budget does not cover the cell and all reserves.')
    unreserved = max(ZERO, number(proof['buy_reserve'], 'BUY reserve') - number(position['openOrderInitialMargin'], 'native BUY margin'))
    if number(available, 'available') + release < cost + number(proof['fee_reserve'], 'fees') + unreserved:
        raise ValueError('Free USDT does not cover purchases and other reserves.')
    return dict(price=str(ask), response=str(response), quantity=str(qty), release=str(release),
                beforePosition=fingerprint(position), step=str(step), cashProof=proof)


def _save(database, journal, status, proof=None):
    with database.connect() as c:
        c.execute('UPDATE grid_sell_reseeds SET status=%s,proof=%s,updated_at=now() WHERE id=%s',
                  (status, Jsonb(proof or journal['proof']), journal['id']))
    journal['status'] = status
    if proof is not None:
        journal['proof'] = proof


def _position(client, symbol):
    p = next((p for p in client.position(symbol['symbol']).get('list', [])
                 if p['symbol'] == symbol['symbol'] and number(p['size'], 'size') > ZERO), None)
    return budget_position(client, p) if p else None


def supervise(worker, client, symbol, position):
    """Return True when a prepared attempt/recovery owns this worker pass.

    Even a confirmed pre-send abort retains scheduling priority so a new full
    BUY trail cannot postpone the next fresh reseed attempt.
    """
    if not enabled(client, symbol):
        return
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with worker.database.connect() as c:
        journal = c.execute("""SELECT * FROM grid_sell_reseeds WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s AND status NOT IN ('DONE','CANCELLED','ABORTED') ORDER BY created_at LIMIT 1""", scope).fetchone()
    try:
        position = budget_position(client, position) if position else position
        if journal:
            recover(worker, client, symbol, journal)
            return True  # Keep priority even after a safe pre-send abort.
        if not supplementary_entry_allowed(symbol):
            state(worker.database, symbol, 'PAUSED', 'Auto-adding SELL is disabled. The regular Grid continues to work.')
            return
        with worker.database.connect() as c:
            retired=c.execute("SELECT 1 FROM grid_order_cancellations WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND pair_id IS NULL AND status='DONE' LIMIT 1",scope).fetchone()
        if retired:
            state(worker.database,symbol,'MANUAL_CANCELLED','Auto-adding SELL is disabled in this cycle after manually canceling a cell.')
            return
        if worker._buy_is_paused(symbol) or not position or number(position['size'], 'size') != number(symbol['initial_tp_reserve_quantity'], 'reserve'):
            return
        worker._assert_new_live_exposure_enabled(symbol['run_id'])
        if symbol.get('auto_margin_enabled'):
            from .grid_auto_margin import liquidation_facts
            if liquidation_facts(position)[3] < 3:
                raise ValueError('Auto margin must finish first: the distance to liquidation is below its threshold.')
        from .grid_buy_trailing import yield_for_sell
        if not yield_for_sell(worker, client, symbol):
            raise ValueError('First, an accurate confirmation of the sent BUY transfer is required.')
        with worker.database.connect() as c:
            run = c.execute('SELECT * FROM grid_runs WHERE id=%s', (symbol['run_id'],)).fetchone()
            orders = c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchall()
            levels = c.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s', scope[:2]).fetchall()
            initial = c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchone()
        from .grid_operations import grid_operations
        from .grid_buy_trailing import reserves_pending
        if (grid_operations(worker.database, run['user_id'], run['exchange_connection_id'])
                or reserves_pending(worker.database, symbol)):
            raise ValueError('Another account operation or BUY transfer must complete first.')
        if not initial or initial['status'] not in {'CONFIRMED', 'NOT_REQUIRED'}:
            raise ValueError('The original budget has not been confirmed.')
        if margin_mode(client, symbol['symbol']) != 'ISOLATED_MARGIN':
            raise ValueError('SELL recovery requires isolated.')
        proof = rebalance_budget_margin(worker.database, client, symbol, initial, position=position, dry_run=True)
        if not isinstance(proof, dict):
            raise ValueError('The cycle cash reconciliation has not been completed.')
        book = client.orderbook(symbol['symbol'], limit=1)
        tick = next(v for v in client.instrument_info(symbol['symbol'])['list'] if v['symbol'] == symbol['symbol'])['priceFilter']['tickSize']
        native = client.open_orders_for_symbol(symbol['symbol']).get('list') or []
        available = available_usdt(client)
        proposed = quote(symbol, position, levels, orders, native, proof, book, tick, available)
        # A proven zero-fill may be reconsidered only on a fresh admission,
        # mirroring SHORT's lastAttemptKey without a polling-driven FOK loop.
        attempt_key = hashlib.sha256(json.dumps(proposed, sort_keys=True, default=str).encode()).hexdigest()
        with worker.database.connect() as c:
            repeated = c.execute("""SELECT 1 FROM grid_sell_reseeds WHERE run_id=%s AND symbol=%s
                AND cycle_number=%s AND status='CANCELLED' AND proof->>'attemptKey'=%s LIMIT 1""",
                (*scope, attempt_key)).fetchone()
        if repeated:
            state(worker.database, symbol, 'WAITING', 'FOK did not fill; waiting for changed conditions. TP is preserved.')
            return
        proposed['attemptKey'] = attempt_key
        if getattr(client, 'exchange', '') == 'BYBIT' and Decimal(proposed['release']) > ZERO:
            raise ValueError('Bybit has not confirmed isolated-margin return history; available budget without returning margin is required.')
        # A zero-fill retry consumes the same already-funded protection, not a
        # new enlarged percentage created by our own previous top-up.
        with worker.database.connect() as c:
            funded = c.execute('''SELECT j.id,j.proof FROM grid_sell_reseeds j
                JOIN grid_orders o ON o.id=j.order_id
                WHERE j.run_id=%s AND j.symbol=%s AND j.cycle_generation=%s
                  AND j.proof->'marginProtection'->>'confirmed'='true'
                  AND j.status IN ('ABORTED','CANCELLED')
                  AND NOT EXISTS (SELECT 1 FROM grid_margin_returns mr WHERE mr.run_id=j.run_id AND mr.symbol=j.symbol AND mr.cycle_generation=j.cycle_generation AND mr.status='DONE' AND mr.updated_at>j.created_at)
                  AND o.status IN ('RESEED_ABORTED','CANCELLED') AND COALESCE(o.executed_quantity,0)=0
                ORDER BY j.created_at DESC LIMIT 1''',
                (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchone()
        carried = None
        if funded:
            inventory = funded['proof']['protectionInventory']
            if (Decimal(inventory['size']) == Decimal(position['size'])
                    and Decimal(inventory['average']) == Decimal(position['avgPrice'])):
                carried = funded
        from .grid_reseed_margin import snapshot as margin_snapshot
        # Ordinary replenishment admits at the shared 3% floor. Native distance
        # and earlier funded targets are audit facts, not a ratcheting policy.
        protection = margin_snapshot(client, symbol, proposed['price'], release=proposed['release'],
            target=Decimal('.03'))
        if carried:
            proposed['inheritedProtectionId'] = str(carried['id'])
            # A fresh native shortfall is a new delta, never a replay of the
            # parent's already confirmed transfer or a larger target.
            proposed['protectionCorrectionRequired'] = protection['marginUsdt']
        proposed['protectionTargetPct'] = protection['targetDistancePct']
        proposed['protectionInventory'] = {k: protection[k] for k in ('size', 'average')}
        # Do not return collateral until the entire protected operation is
        # affordable, including the top-up that restores any returned collateral.
        cost = Decimal(proposed['quantity'])*Decimal(proposed['price'])*(1/Decimal(symbol['leverage'])+Decimal(symbol['taker_fee_rate']))
        unreserved = max(ZERO, Decimal(proof['buy_reserve'])-Decimal(position['openOrderInitialMargin']))
        if Decimal(available)+Decimal(proposed['release']) < Decimal(protection['marginUsdt'])+cost+Decimal(proof['fee_reserve'])+unreserved:
            raise ValueError('Available USDT is insufficient for liquidation protection, the additional buy and reserves. No margin return was submitted.')
        fresh = _position(client, symbol)
        if not fresh or fingerprint(fresh) != fingerprint(position):
            raise ValueError('The position changed before the SELL recovery.')
        # No cross-run operation may create a competing restoration intention.
        with worker.database.connect() as guard:
            if not guard.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok',
                                 ('sell-reseed:' + str(run['exchange_connection_id']),)).fetchone()['ok']:
                return
            if grid_operations(worker.database, run['user_id'], run['exchange_connection_id']):
                return
            identity = str(uuid.uuid4()); source_id = str(uuid.uuid4())
            link = worker._link(symbol['run_id'], symbol['symbol'], symbol['cycle_number'], 'R', buy_count(symbol))
            proposed['returnStartMs'] = client._clock_ms()
            with worker.database.connect() as c:
                c.execute("""INSERT INTO grid_orders(id,run_id,symbol,cycle_number,level_index,order_link_id,
                    role,side,order_type,price,quantity,status,reduce_only,post_only,time_in_force,buy_reentry_quote)
                    VALUES (%s,%s,%s,%s,%s,%s,'CELL_BUY','Buy','Limit',%s,%s,'RESEED_PLANNED',false,false,'FOK',%s)""",
                    (source_id, *scope, buy_count(symbol), link, proposed['price'], proposed['quantity'],
                     Jsonb(dict(kind='AUTO_SELL_RESEED', reseedId=identity))))
                margin_id = None
                if Decimal(proposed['release']) > ZERO:
                    detail = {**proposed, 'kind': 'INVENTORY_RESTORE_RELEASE', 'sourceId': source_id}
                    margin_id = c.execute("""INSERT INTO grid_budget_margin_rebalances(run_id,symbol,cycle_number,snapshot_key,status,amount_usdt,proof)
                        VALUES (%s,%s,%s,%s,'SUBMITTING',%s,%s) RETURNING id""",
                        (*scope, 'auto-sell-reseed:' + identity, -Decimal(proposed['release']), Jsonb(detail))).fetchone()['id']
                journal = c.execute("""INSERT INTO grid_sell_reseeds(id,run_id,symbol,cycle_number,cycle_generation,status,order_id,margin_journal_id,proof)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                    (identity, *scope, symbol['cycle_generation'], 'RETURN_SUBMITTING' if margin_id else 'READY', source_id, margin_id, Jsonb(proposed))).fetchone()
            if margin_id:
                try:
                    client.reduce_margin(symbol['symbol'], proposed['release'])
                except Exception as exc:
                    if getattr(exc, 'rejected', False):
                        with worker.database.connect() as c:
                            c.execute("UPDATE grid_budget_margin_rebalances SET status='NOT_REQUIRED',amount_usdt=0,error_text=%s WHERE id=%s", (str(exc), margin_id))
                            c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s", (source_id,))
                        _save(worker.database, journal, 'ABORTED')
                        state(worker.database, symbol, 'WAITING', 'The exchange rejected the budget return; SELL repurchase was not sent.')
                        return
                    with worker.database.connect() as c:
                        c.execute("UPDATE grid_budget_margin_rebalances SET status='UNCERTAIN',error_text=%s WHERE id=%s", (str(exc), margin_id))
                    state(worker.database, symbol, 'UNCERTAIN', 'Margin return for SELL is pending confirmation; the request is not repeated.')
                    return
            recover(worker, client, symbol, journal)
            return True
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        state(worker.database, symbol, 'WAITING', f'SELL recovery pending verification: {exc}')


def advance(worker, client, symbol, position):
    """Advance a confirmed margin acknowledgement without another global pass.

    One durable attempt owns this call. Missing proof still returns without
    replay; only the freshly accepted margin phase gets an immediate read.
    """
    supervise(worker, client, symbol, position)
    with worker.database.connect() as c:
        journal = c.execute("""SELECT * FROM grid_sell_reseeds WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s AND status='MARGIN_ACCEPTED' ORDER BY created_at LIMIT 1""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchone()
    if journal:
        try:
            recover(worker, client, symbol, journal)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            state(worker.database, symbol, 'WAITING', f'SELL recovery pending verification: {exc}')


def recover(worker, client, symbol, journal, *, allow_send=True):
    if str(journal['cycle_generation']) != str(symbol['cycle_generation']):
        raise ValueError('The generation of the SELL recovery operation has changed.')
    proof = journal['proof']
    with worker.database.connect() as c:
        source = c.execute('SELECT * FROM grid_orders WHERE id=%s', (journal['order_id'],)).fetchone()
    if journal['status'] == 'RETURN_SUBMITTING':
        history = client.position_margin_history_window(symbol['symbol'], start_ms=int(proof['returnStartMs']), end_ms=client._clock_ms())
        matches = [v for v in history.get('list', []) if v['symbol'] == symbol['symbol']
                   and v.get('positionSide') == 'BOTH' and v.get('asset') == 'USDT'
                   and v['deltaType'] == 'USER_ADJUST' and v['type'] == 2
                   and Decimal(v['amount']) == -Decimal(proof['release'])]
        if history.get('historyComplete') is not True or len(matches) != 1:
            state(worker.database, symbol, 'UNCERTAIN', 'Margin return for SELL is not confirmed exactly; resubmission blocked.')
            return
        returned = dict(time=int(matches[0]['time']), amount=str(-Decimal(proof['release'])))
        with worker.database.connect() as c:
            c.execute("UPDATE grid_budget_margin_rebalances SET status='CONFIRMED',proof=proof || %s,updated_at=now() WHERE id=%s",
                      (Jsonb(dict(confirmedReturn=returned)), journal['margin_journal_id']))
        _save(worker.database, journal, 'READY')
    if journal['status'] in {'MARGIN_SUBMITTING', 'MARGIN_ACCEPTED'}:
        from .exchange.grid_margin import confirmed_addition
        protection = proof['marginProtection']
        # Binance can recover a lost response from exact complete native history.
        # Bybit requires its native response; an unknown send is never replayed.
        batch = dict(protection, status='MARGIN_ACCEPTED')
        if not confirmed_addition(client, symbol['symbol'], batch):
            state(worker.database, symbol, 'UNCERTAIN', 'The margin for repurchase SELL is awaiting exact confirmation; repetition is prohibited.')
            return
        protection['confirmed'] = True
        _save(worker.database, journal, 'READY', proof)
    if journal['status'] == 'READY' and not supplementary_entry_allowed(symbol):
        with worker.database.connect() as c:
            c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s AND status='RESEED_PLANNED'", (source['id'],))
        _save(worker.database, journal, 'ABORTED')
        state(worker.database, symbol, 'PAUSED', 'Automatic SELL restoration is disabled. The already purchased quantity retains its SELL order.')
        return
    if journal['status'] == 'READY':
        fresh = _position(client, symbol)
        if (worker._buy_is_paused(symbol) or symbol['status'] != 'RUNNING' or not fresh
                or number(fresh['size'], 'size') != number(symbol['initial_tp_reserve_quantity'], 'reserve')):
            with worker.database.connect() as c:
                c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s AND status='RESEED_PLANNED'", (source['id'],))
            _save(worker.database, journal, 'ABORTED')
            state(worker.database, symbol, 'WAITING', 'SELL repurchase canceled before sending: BUY pause or position change.')
            return
        if not allow_send:
            return
        if symbol.get('auto_margin_enabled'):
            from .grid_auto_margin import liquidation_facts
            if liquidation_facts(fresh)[3] < 3:
                with worker.database.connect() as c:
                    c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s", (source['id'],))
                _save(worker.database, journal, 'ABORTED')
                state(worker.database, symbol, 'WAITING', 'After margin return, automargin is required; repurchase canceled.')
                return
        # Re-prove cash before reading the final book. An unsent intention may
        # adopt this newly admitted cap; a sent BUY/margin is never replayed.
        scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
        with worker.database.connect() as c:
            initial = c.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchone()
            levels = c.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s', scope[:2]).fetchall()
            orders = c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchall()
        money = rebalance_budget_margin(worker.database, client, symbol, initial, position=fresh, dry_run=True)
        if not isinstance(money, dict):
            raise ValueError('Reconciliation of the returned budget has not been completed.')
        book = client.orderbook(symbol['symbol'], limit=1)
        tick = next(v for v in client.instrument_info(symbol['symbol'])['list'] if v['symbol'] == symbol['symbol'])['priceFilter']['tickSize']
        native = client.open_orders_for_symbol(symbol['symbol']).get('list') or []
        available = available_usdt(client)
        check = quote(symbol, fresh, levels, orders, native, money, book, tick, available)
        if Decimal(check['release']) > ZERO:
            raise ValueError('The returned budget is insufficient. No additional return is submitted.')
        if Decimal(check['quantity']) != Decimal(proof['quantity']):
            raise ValueError('The cell volume has changed; updating the repurchase limit is prohibited.')
        if any(Decimal(check[k]) != Decimal(proof[k]) for k in ('price','response')):
            # This is a full fresh cash/ownership/NET/TP admission, not a
            # slippage allowance. Preserve prior caps and immutable transfer
            # proofs; only an unsubmitted local FOK intention can be refreshed.
            proof.setdefault('admissionHistory', []).append({
                k: proof[k] for k in ('price','response','cashProof')})
            for key in ('price','response','cashProof'):
                proof[key]=check[key]
            proof['latestAdmission']=check
            with worker.database.connect() as c:
                claimed=c.execute("""UPDATE grid_orders SET price=%s,updated_at=now()
                    WHERE id=%s AND status='RESEED_PLANNED' AND exchange_order_id IS NULL
                    RETURNING id""", (check['price'], source['id'])).fetchone()
                if not claimed:
                    raise ValueError('The additional purchase has already been sent; its limit does not change.')
                c.execute("UPDATE grid_sell_reseeds SET proof=%s,updated_at=now() WHERE id=%s AND status='READY'",
                          (Jsonb(proof),journal['id']))
        from .grid_reseed_margin import snapshot as margin_snapshot
        protection = margin_snapshot(client, symbol, proof['price'],
            target=Decimal('.03'))
        inventory = proof.get('protectionInventory') or {k: protection[k] for k in ('size', 'average')}
        if any(Decimal(protection[k]) != Decimal(inventory[k]) for k in inventory):
            with worker.database.connect() as c:
                c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s", (source['id'],))
            _save(worker.database, journal, 'ABORTED')
            state(worker.database, symbol, 'WAITING', 'The position changed during margin protection; repurchase canceled.')
            return
        # Migrate only the unsent BUY admission. Never rewrite a sent margin
        # quote: its immutable amount and native identity reconcile the transfer.
        previous_target = proof.get('protectionTargetPct')
        if previous_target is not None and Decimal(previous_target) != Decimal('3'):
            proof.setdefault('previousProtectionTargetPct', previous_target)
        proof['protectionTargetPct'] = protection['targetDistancePct']
        proof.setdefault('protectionInventory', inventory)
        amount = Decimal(protection['marginUsdt'])
        if amount > ZERO:
            if proof.get('marginProtection'):
                # No BUY was sent. Retire this stale cap so a fresh quote can
                # reuse the confirmed collateral at the shared admission floor.
                with worker.database.connect() as c:
                    c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s AND status='RESEED_PLANNED'", (source['id'],))
                _save(worker.database, journal, 'ABORTED')
                state(worker.database, symbol, 'WAITING', 'The old repurchase limit has been removed; the new calculation uses the added protection without top-up.')
                return
            if proof.get('inheritedProtectionId'):
                # Native liqPrice quantization may hide a correction smaller
                # than one price tick. Bound that uncertainty by q*tick; do not
                # repeatedly transfer sub-tick deltas invisible in native proof.
                rounding = (Decimal(protection['size'])*Decimal(protection['tick'])/
                            Decimal(protection['risk']['marginMultiplier'])).quantize(Decimal('.0001'),rounding=ROUND_UP)
                protection = dict(protection, requiredDeficitUsdt=str(amount),
                    nativeRoundingReserveUsdt=str(rounding), correctionOf=proof['inheritedProtectionId'],
                    marginUsdt=str(amount+rounding))
                amount = Decimal(protection['marginUsdt'])
            cost = Decimal(proof['quantity'])*Decimal(proof['price'])*(1/Decimal(symbol['leverage'])+Decimal(symbol['taker_fee_rate']))
            unreserved = max(ZERO, Decimal(money['buy_reserve'])-Decimal(fresh['openOrderInitialMargin']))
            if Decimal(available) < amount+cost+Decimal(money['fee_reserve'])+unreserved:
                raise ValueError('Insufficient available USDT for liquidation protection, the additional buy and reserves.')
            latest = _position(client, symbol)
            if not latest or fingerprint(latest) != fingerprint(fresh):
                raise ValueError('The position was changed before the protective margin was added.')
            proof['marginProtection'] = dict(quote=protection, margin_sent_ms=client._clock_ms(),
                                             margin_response=None, confirmed=False)
            _save(worker.database, journal, 'MARGIN_SUBMITTING', proof)
            try:
                response = client.add_margin(symbol['symbol'], str(amount))
            except Exception as exc:
                if getattr(exc, 'rejected', False):
                    with worker.database.connect() as c:
                        c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s", (source['id'],))
                    _save(worker.database, journal, 'ABORTED')
                    state(worker.database, symbol, 'WAITING', 'The exchange rejected the protective margin top-up; the additional buy was not submitted.')
                    return
                state(worker.database, symbol, 'UNCERTAIN', 'The margin-addition outcome is unknown. Additional buys and repeat transfers are blocked.')
                return
            proof['marginProtection']['margin_response'] = response
            _save(worker.database, journal, 'MARGIN_ACCEPTED', proof)
            state(worker.database, symbol, 'WAITING', 'Margin sent; additional purchase is awaiting native confirmation.')
            return
        # Persist the target even if no margin transfer was required.
        proof['protectionCheck'] = protection
        _save(worker.database, journal, 'READY', proof)
        latest = _position(client, symbol)
        if not latest or fingerprint(latest) != fingerprint(fresh):
            raise ValueError('The position changed before the additional purchase was sent.')
        if ('mark' in protection and (Decimal(latest['markPrice']) < min(Decimal(protection['mark']), Decimal(proof['price']))
                or Decimal(latest['liqPrice']) > Decimal(protection['currentLiquidation']))):
            raise ValueError('The market changed after the protection was calculated; need a new check before BUY.')
        worker._assert_new_live_exposure_enabled(symbol['run_id'])
        with worker.database.connect() as c:
            claimed = c.execute("UPDATE grid_orders SET status='SUBMISSION_UNCERTAIN' WHERE id=%s AND status='RESEED_PLANNED' RETURNING id", (source['id'],)).fetchone()
            if not claimed:
                raise ValueError('The purchase intent has already been sent; repetition is prohibited.')
            c.execute("UPDATE grid_sell_reseeds SET status='BUY_SUBMITTING',updated_at=now() WHERE id=%s", (journal['id'],))
        journal['status'] = 'BUY_SUBMITTING'
        try:
            result = client.place_order(symbol=symbol['symbol'], side='Buy', order_type='Limit',
                quantity=proof['quantity'], price=proof['price'], time_in_force='FOK', reduce_only=False, order_link_id=source['order_link_id'])
        except Exception as exc:
            if getattr(exc, 'rejected', False):
                with worker.database.connect() as c:
                    c.execute("UPDATE grid_orders SET status='RESEED_ABORTED' WHERE id=%s", (source['id'],))
                proof['buyRejection'] = dict(exchange=client.exchange,
                    code=getattr(exc, 'ret_code', None), message=str(exc))
                _save(worker.database, journal, 'ABORTED', proof)
                state(worker.database, symbol, 'WAITING',
                      'The exchange rejected the additional purchase of SELL: ' + str(exc))
                return
            state(worker.database, symbol, 'UNCERTAIN', 'SELL repurchase sent; We are waiting for the exact status of the exchange, repetition is prohibited.')
            return
        if result.get('orderId'):
            with worker.database.connect() as c:
                c.execute("UPDATE grid_orders SET exchange_order_id=%s,status='SUBMITTED' WHERE id=%s", (str(result['orderId']), source['id']))
            source['exchange_order_id'] = str(result['orderId'])
    facts = client.order_history(symbol['symbol'], order_link_id=source['order_link_id']).get('list') or []
    if not facts:
        state(worker.database, symbol, 'UNCERTAIN', 'The exchange has not yet confirmed the additional purchase of SELL; the request is not repeated.')
        return
    fact, filled = exact_buy_fact(source, facts)
    if fact['orderStatus'] in {'Cancelled', 'Rejected', 'Deactivated'} and filled == ZERO:
        with worker.database.connect() as c:
            c.execute("UPDATE grid_orders SET exchange_order_id=%s,status='CANCELLED',executed_quantity=0 WHERE id=%s", (str(fact['orderId']), source['id']))
        _save(worker.database, journal, 'CANCELLED')
        state(worker.database, symbol, 'WAITING', 'FOK did not fill; TP and ordinary BUY orders are preserved.')
        return
    if fact['orderStatus'] != 'Filled' or filled != number(proof['quantity'], 'quantity'):
        raise ValueError('FOK is not confirmed by the full cell; reconciliation required.')
    with worker.database.connect() as c:
        c.execute("UPDATE grid_orders SET exchange_order_id=%s,status='FILLED',executed_quantity=%s WHERE id=%s", (str(fact['orderId']), filled, source['id']))
    _save(worker.database, journal, 'BOUGHT')
    fresh = _position(client, symbol)
    if not fresh or symbol['status'] != 'RUNNING':
        _save(worker.database, journal, 'DONE')
        state(worker.database, symbol, 'DONE', 'Additional purchase confirmed; the cycle closes, no new SELL orders are created.')
        return
    if not allow_send:
        return  # Reconcile TP/SL and lifecycle before creating an ordinary SELL.
    worker._place_cell(client, symbol, side='Sell', level_index=source['level_index'] + 1,
        price=Decimal(proof['response']), paired_order_id=str(source['id']), source_fill_quantity=filled,
        cell_min_net_usdt=symbol['min_net_profit_usdt'])
    with worker.database.connect() as c:
        sell = c.execute("SELECT * FROM grid_orders WHERE paired_order_id=%s AND role='CELL_SELL' LIMIT 1", (source['id'],)).fetchone()
    if not sell:
        raise ValueError('The purchased cell is awaiting its own SELL.')
    _save(worker.database, journal, 'DONE')
    state(worker.database, symbol, 'DONE', 'The cell has been purchased; own SELL created' + (' and sent.' if sell.get('exchange_order_id') else ' and is awaiting exchange approval.') + ' TP reserve saved.')


def reconcile_before_lifecycle(worker, client, symbol):
    """Resolve non-idempotent writes before a flat/TP snapshot advances cycles."""
    if not enabled(client, symbol):
        return False
    with worker.database.connect() as c:
        journal = c.execute("""SELECT * FROM grid_sell_reseeds WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s AND status NOT IN ('DONE','CANCELLED','ABORTED') ORDER BY created_at LIMIT 1""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchone()
    if not journal:
        return False
    try:
        recover(worker, client, symbol, journal, allow_send=False)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        state(worker.database, symbol, 'UNCERTAIN', f'SELL recovery reconciliation required first: {exc}')
        return True
    return journal['status'] not in (*TERMINAL, 'READY', 'BOUGHT')
