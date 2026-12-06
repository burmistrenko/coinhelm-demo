"""Opening-freeze adapter for ordinary LONG (grid_run_symbols / grid_orders).

Uses the shared decision in grid_opening_freeze.  The freeze is the existing
BUY pause with origin PROTECTION: BUYs are cancelled with exchange proof and
their remainders are kept as BUY_PAUSED rows at the same level, price and lot.
On release they return to WAITING_POST_ONLY and the normal placement places
them again (PostOnly, normal funds checks).  A manual or streak pause is never
taken over or released here.
"""
from decimal import Decimal

from psycopg.types.json import Jsonb

from . import grid_opening_freeze as core
from .grid_buy_streak import event

ZERO = Decimal(0)


def _size(position):
    return Decimal(str((position or {}).get('size') or '0'))


def supervise(worker, client, symbol, position):
    if not symbol.get('opening_freeze_enabled') or symbol.get('status') != 'RUNNING':
        return
    qty = _size(position)
    pct = core.distance(position, allow_short=False) if qty > ZERO else None
    current = symbol.get('opening_freeze')
    new = core.next_state(current, pct, side='Buy', flat=qty == ZERO)
    change = core.transition(current, new)
    scope = (symbol['run_id'], symbol['symbol'])
    if change == 'RESUME':
        if not _release(worker, client, symbol, new):
            return  # Cancels are not proved yet; the freeze stays.
    elif new != current:
        with worker.database.connect() as db:
            db.execute('UPDATE grid_run_symbols SET opening_freeze=%s WHERE run_id=%s AND symbol=%s',
                       (Jsonb(new) if new else None, *scope))
            if change == 'FREEZE':
                paused = db.execute("""UPDATE grid_run_symbols SET buy_paused=true,buy_pause_origin='PROTECTION',
                    buy_pause_state='PAUSING',buy_pause_error=NULL,buy_policy_revision=buy_policy_revision+1
                    WHERE run_id=%s AND symbol=%s AND status='RUNNING' AND NOT buy_paused RETURNING *""", scope).fetchone()
                event(db, symbol, 'PROTECTION_FREEZE', {'distancePct': str(pct), 'freezePct': str(core.FREEZE_PCT),
                                                        'resumePct': str(core.RESUME_PCT), 'tookPause': bool(paused)})
                if paused:
                    symbol.update(paused)
        symbol['opening_freeze'] = new
    # Cancellation proof is driven by the worker's normal _supervise_buy_pause.
    if core.frozen(symbol.get('opening_freeze')):
        transfer(worker, client, symbol, position)


def _release(worker, client, symbol, new):
    scope = (symbol['run_id'], symbol['symbol'])
    if symbol.get('buy_pause_origin') != 'PROTECTION':
        # Someone else owns the pause (manual/streak): only drop the freeze.
        with worker.database.connect() as db:
            db.execute('UPDATE grid_run_symbols SET opening_freeze=NULL WHERE run_id=%s AND symbol=%s', scope)
            event(db, symbol, 'PROTECTION_RESUME', {'pauseOwner': symbol.get('buy_pause_origin')})
        symbol['opening_freeze'] = None
        return True
    worker._supervise_buy_pause(client, symbol)
    with worker.database.connect() as db:
        fresh = db.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s', scope).fetchone()
    if fresh['buy_pause_state'] != 'PAUSED':
        return False
    worker._assert_new_live_exposure_enabled(symbol['run_id'])
    with worker.database.connect() as db:
        blocked = db.execute("""SELECT id FROM grid_commands WHERE run_id=%s AND (symbol=%s OR symbol IS NULL)
            AND command IN ('STOP_ALL','STOP_SYMBOL','CLOSE_POSITION','KEEP_POSITION','RESTART_SYMBOL','PAUSE_BUYS')
            AND status IN ('PENDING','PROCESSING') LIMIT 1""", scope).fetchone()
        if blocked:
            return False
        changed = db.execute("""UPDATE grid_run_symbols SET buy_paused=false,buy_pause_state='ACTIVE',buy_pause_origin='NONE',
            buy_pause_error=NULL,buy_policy_revision=buy_policy_revision+1,opening_freeze=NULL
            WHERE run_id=%s AND symbol=%s AND status='RUNNING' AND buy_pause_origin='PROTECTION'
            AND buy_pause_state='PAUSED' RETURNING *""", scope).fetchone()
        if not changed:
            return False
        db.execute("""UPDATE grid_orders SET status='WAITING_POST_ONLY',updated_at=now() WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s AND status='BUY_PAUSED'""", (*scope, symbol['cycle_number']))
        event(db, symbol, 'PROTECTION_RESUME', {'pauseOwner': 'PROTECTION'})
    symbol.update(changed)
    return True


def transfer(worker, client, symbol, position):
    """Step 4: move freed collateral of this LONG into its position margin, once per freeze."""
    state = symbol.get('opening_freeze')
    if not core.needs_topup(state) or not symbol.get('buy_paused') or symbol.get('buy_pause_state') != 'PAUSED':
        return  # BUY cancels are not proved yet: their collateral is still held.
    from .exchange.bybit import account_margin_mode
    from .grid_auto_margin import _fresh, liquidation_facts
    from .grid_neutral_portfolio import native_committed, remaining, reserved
    from .grid_operations import grid_operations
    from .multi_grid import _native_free_usdt
    database = worker.database
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with database.connect() as db:
        last = db.execute('''SELECT status FROM grid_auto_margin_transfers WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s ORDER BY id DESC LIMIT 1''', scope).fetchone()
        run = db.execute('SELECT user_id,exchange_connection_id FROM grid_runs WHERE id=%s', (symbol['run_id'],)).fetchone()
    if last and last['status'] in {'SUBMITTING', 'UNCERTAIN', 'ACCEPTED'}:
        return  # The auto-margin reconciler owns an unproved transfer.
    account = str(run['exchange_connection_id'])
    claimed = None
    with database.connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (account,))
        if grid_operations(database, str(run['user_id']), account):
            return
        mode = (client.symbol_margin_mode(symbol['symbol']) if getattr(client, 'exchange', '') == 'BINANCE'
                else account_margin_mode(client.account_info()))
        budget = Decimal(str(symbol['investment_usdt']))
        held = native_committed(client, [symbol['symbol']]).get(symbol['symbol'])
        native_free = _native_free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN')
        own = remaining(budget, symbol['symbol'], {symbol['symbol']: held} if held is not None else {})
        available = core.available_excluding(native_free, reserved(database, account, ordinary=True, client=client), own)
        amount, reason = core.topup_amount(budget, held, available)
        if mode != 'ISOLATED_MARGIN':
            amount, reason = None, 'Margin transfer is available only for Isolated.'
        fresh = _fresh(client, symbol) if amount is not None else None
        if amount is not None and not fresh:
            amount, reason = None, 'The exchange has not confirmed the position; the margin transfer is waiting.'
        policy = db.execute('''SELECT status,opening_freeze FROM grid_run_symbols WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s FOR UPDATE''', scope).fetchone()
        if not policy or policy['status'] != 'RUNNING' or not core.needs_topup(policy['opening_freeze']):
            return
        if amount is None:
            new = core.skipped(policy['opening_freeze'], reason)
            db.execute('UPDATE grid_run_symbols SET opening_freeze=%s WHERE run_id=%s AND symbol=%s', (Jsonb(new), *scope[:2]))
            symbol['opening_freeze'] = new
            return
        _, liq, _, distance = liquidation_facts(fresh)
        facts = {'source': core.SOURCE, 'freezeSince': state['since'], 'amountUsdt': str(amount),
                 'liquidation': str(liq), 'distancePct': str(distance), 'budgetUsdt': str(budget),
                 'heldUsdt': str(held), 'availableUsdt': str(available),
                 'positionBefore': {k: fresh.get(k) for k in (
                     'liqPrice', 'size', 'avgPrice', 'isolatedWallet', 'positionIM', 'updateTime', 'updatedTime')}}
        claimed = db.execute('''INSERT INTO grid_auto_margin_transfers(run_id,symbol,cycle_number,status,amount_usdt,facts)
            VALUES (%s,%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
                             (*scope, amount, Jsonb(facts))).fetchone()
        if not claimed:
            return
        new = core.sent(policy['opening_freeze'], amount, claimed['id'])
        verifying = {'status': 'VERIFYING', 'source': core.SOURCE,
                     'message': f'Position protection: transferring {amount} USDT of the freed grid budget to margin.'}
        db.execute('UPDATE grid_run_symbols SET opening_freeze=%s,auto_margin_state=%s WHERE run_id=%s AND symbol=%s',
                   (Jsonb(new), Jsonb(verifying), *scope[:2]))
        event(db, symbol, 'PROTECTION_MARGIN_SEND', {k: facts[k] for k in
              ('amountUsdt', 'heldUsdt', 'availableUsdt', 'budgetUsdt', 'distancePct')})
    symbol.update(opening_freeze=new, auto_margin_state=verifying)
    try:
        client.add_margin(symbol['symbol'], format(amount, 'f'))
    except Exception as exc:
        status = 'REJECTED' if getattr(exc, 'rejected', False) else 'UNCERTAIN'
        with database.connect() as db:
            db.execute('UPDATE grid_auto_margin_transfers SET status=%s,error_text=%s,updated_at=now() WHERE id=%s',
                       (status, str(exc), claimed['id']))
            state = {'status': 'BLOCKED' if status == 'REJECTED' else 'UNCERTAIN', 'source': core.SOURCE,
                     'message': f'Margin transfer: {status}. {exc}. Retry is blocked until reconciliation.'}
            db.execute('UPDATE grid_run_symbols SET auto_margin_state=%s WHERE run_id=%s AND symbol=%s',
                       (Jsonb(state), *scope[:2]))
        symbol['auto_margin_state'] = state
        return
    with database.connect() as db:
        db.execute("UPDATE grid_auto_margin_transfers SET status='ACCEPTED',updated_at=now() WHERE id=%s", (claimed['id'],))
