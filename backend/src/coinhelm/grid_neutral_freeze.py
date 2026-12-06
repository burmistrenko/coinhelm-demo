"""Opening-freeze adapter for SHORT and Neutral (neutral_grid_runs / neutral_grid_orders).

Uses the shared decision in grid_opening_freeze.  A frozen opening order is
cancelled with the existing paused-cancel flag, so reconciliation re-creates
the same cell as a WAITING intent with the same price and remaining lot; the
send gate refuses frozen openings until the run is released.  SHORT also sets
short_pause_origin='PROTECTION' so every SHORT opening path (reseed, shift,
cycle budget) stays closed exactly as under a manual SELL pause.
"""
from decimal import Decimal

from psycopg.types.json import Jsonb

from . import grid_opening_freeze as core
from .grid_neutral import ZERO, is_short, journal, number, order_fact


def enabled(plan):
    return (plan or {}).get('openingFreezePolicy') == core.POLICY


def opening(plan, order, side):
    """An order that opens a cell on the side that enlarges the position."""
    if order.get('kind') != 'CELL' or order.get('interval_index') is None or order['side'] != side:
        return False
    return plan.get('gridType') == 'SHORT' or int(order['leg']) % 2 == 0


def supervise(worker, client, run, orders, opened, data):
    """Called on every RUNNING/ERROR tick before auto-margin. Returns the updated run."""
    # in ERROR the grid's own openings still rest on the exchange and
    # can fill; freezing (cancelling them) is protection and must not stop with ERROR.
    if not enabled(run['plan']) or run['status'] not in {'RUNNING', 'ERROR'}:
        return run
    qty = number(data['signedQuantity'])
    side = 'Buy' if qty > ZERO else 'Sell'
    pct = core.distance(data['position'], allow_short=True) if qty != ZERO else None
    current = run.get('opening_freeze')
    new = core.next_state(current, pct, side=side, flat=qty == ZERO)
    change = core.transition(current, new)
    if new != current:
        with worker.database.connect() as db:
            if change == 'RESUME' and is_short(run['plan']):
                db.execute("UPDATE neutral_grid_runs SET short_pause_origin='NONE' WHERE id=%s AND short_pause_origin='PROTECTION'",
                           (run['id'],))
            if change == 'FREEZE' and is_short(run['plan']):
                db.execute("UPDATE neutral_grid_runs SET short_pause_origin='PROTECTION' WHERE id=%s AND short_pause_origin='NONE'",
                           (run['id'],))
            db.execute('UPDATE neutral_grid_runs SET opening_freeze=%s WHERE id=%s',
                       (Jsonb(new) if new else None, run['id']))
            if change:
                journal(db, run['id'], 'OPENING_FREEZE' if change == 'FREEZE' else 'OPENING_RESUME',
                        {'distancePct': str(pct) if pct is not None else None, 'side': side,
                         'freezePct': str(core.FREEZE_PCT), 'resumePct': str(core.RESUME_PCT)})
            fresh = db.execute('SELECT short_pause_origin FROM neutral_grid_runs WHERE id=%s', (run['id'],)).fetchone()
        run = {**run, 'opening_freeze': new, 'short_pause_origin': fresh['short_pause_origin']}
    if core.frozen(new):
        cancel_openings(worker, client, run, orders, opened, new['side'])
        run = transfer(worker, client, run, orders)
    return run


def cancel_openings(worker, client, run, orders, opened, side):
    from .grid_neutral import cancel_for_reconciliation
    for order in orders:
        if order['status'] != 'OPEN' or order['cancel_sent'] or not opening(run['plan'], order, side):
            continue
        fact = order_fact({**order, 'symbol': run['symbol']}, opened, run['plan'])
        if not fact:
            continue
        with worker.database.connect() as db:
            claimed = db.execute('''UPDATE neutral_grid_orders o SET cancel_sent=true,short_pause_cancel=true
                WHERE o.id=%s AND o.status='OPEN' AND NOT o.cancel_sent AND EXISTS (
                    SELECT 1 FROM neutral_grid_runs n WHERE n.id=o.run_id AND n.status='RUNNING'
                    AND n.opening_freeze IS NOT NULL FOR SHARE) RETURNING o.id''', (order['id'],)).fetchone()
            if not claimed:
                continue
            journal(db, run['id'], 'OPENING_FREEZE_CANCEL_SEND', {'orderId': str(order['id']), 'nativeId': fact['orderId']})
        cancel_for_reconciliation(worker, client, run, order, fact['orderId'])


def held(run, order):
    """Frozen opening intent that must not be sent now."""
    state = run.get('opening_freeze')
    return core.frozen(state) and opening(run['plan'], order, state['side'])


def transfer(worker, client, run, orders):
    """Step 4: move freed collateral of this grid into its position margin, once per freeze."""
    state = run.get('opening_freeze')
    if not core.needs_topup(state):
        return run
    side = state['side']
    if any(o['status'] in ('OPEN', 'SENT', 'UNCERTAIN') and opening(run['plan'], o, side) for o in orders):
        return run  # Opening cancels are not proved yet: their collateral is still held.
    from .exchange.grid_margin import neutral_margin_collateral
    from .grid_auto_margin import liquidation_facts
    from .grid_neutral_auto_margin import PENDING, _attempt, _submit, position_key
    from .grid_neutral_portfolio import native_committed, spendable
    from .grid_operations import grid_operations
    from .multi_grid import _native_free_usdt
    database = worker.database
    last = _attempt(database, run['id'])
    if last and last['status'] in PENDING:
        return run  # The auto-margin reconciler owns an unproved transfer.
    claimed = None
    with database.connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(run['exchange_connection_id']),))
        if grid_operations(database, str(run['user_id']), str(run['exchange_connection_id'])):
            return run
        admission = client.neutral_admission(run['symbol'])
        held = native_committed(client, [run['symbol']]).get(run['symbol'])
        available = spendable(database, run['exchange_connection_id'], _native_free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'),
                              exclude_run=run['id'], ordinary=True, client=client)
        amount, reason = core.topup_amount(run['plan']['budget'], held, available)
        if admission.get('marginMode') != 'ISOLATED_MARGIN':
            amount, reason = None, 'Margin transfer is available only for Isolated.'
        rows = (client.neutral_position(run['symbol']).get('list') or []) if amount is not None else []
        if amount is not None and (len(rows) != 1 or rows[0].get('symbol') != run['symbol']
                                   or Decimal(str(rows[0].get('size') or '0')) == 0):
            amount, reason = None, 'The exchange has not confirmed the position; the margin transfer is waiting.'
        policy = db.execute('SELECT status,opening_freeze FROM neutral_grid_runs WHERE id=%s FOR UPDATE',
                            (run['id'],)).fetchone()
        if not policy or policy['status'] != 'RUNNING' or not core.needs_topup(policy['opening_freeze']):
            return run
        if amount is None:
            new = core.skipped(policy['opening_freeze'], reason)
            db.execute('UPDATE neutral_grid_runs SET opening_freeze=%s WHERE id=%s', (Jsonb(new), run['id']))
            return {**run, 'opening_freeze': new}
        fresh = rows[0]
        _, liq, _, distance = liquidation_facts(fresh, allow_short=True)
        facts = {'source': core.SOURCE, 'freezeSince': state['since'], 'positionKey': position_key(fresh, orders),
                 'liquidation': str(liq), 'distancePct': str(distance), 'direction': 1 if fresh['side'] == 'Sell' else -1,
                 'collateralBefore': str(neutral_margin_collateral(run['exchange'], fresh)),
                 'revision': run['auto_margin_revision'], 'budgetUsdt': str(run['plan']['budget']),
                 'heldUsdt': str(held), 'availableUsdt': str(available)}
        claimed = db.execute("""INSERT INTO grid_auto_margin_transfers(neutral_run_id,symbol,status,amount_usdt,facts)
            VALUES (%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                             (run['id'], run['symbol'], amount, Jsonb(facts))).fetchone()
        if not claimed:
            return run
        new = core.sent(policy['opening_freeze'], amount, claimed['id'])
        db.execute('UPDATE neutral_grid_runs SET opening_freeze=%s WHERE id=%s', (Jsonb(new), run['id']))
        journal(db, run['id'], 'OPENING_FREEZE_MARGIN_SEND', {'amountUsdt': str(amount), **{k: facts[k] for k in
                ('heldUsdt', 'availableUsdt', 'budgetUsdt', 'distancePct')}})
    _submit(database, client, run, claimed['id'], format(amount, 'f'), {})
    return {**run, 'opening_freeze': new}
