"""Pause opening SELL cells without stopping owned BUY or exit supervision."""

from psycopg.types.json import Jsonb

from .grid_buy_streak import projection
from .grid_neutral import entry_enabled, journal, order_fact


def set_policy(database, account, identity, *, paused=None, limit=None):
    with database.connect() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(identity),))
        run = db.execute('''SELECT * FROM neutral_grid_runs WHERE id=%s AND user_id=%s AND exchange_connection_id=%s
            AND status='RUNNING' AND plan->>'gridType'='SHORT' FOR UPDATE''',
            (identity, account['user_id'], account['id'])).fetchone()
        if not run:
            raise ValueError('The SHORT cycle has changed. Update your card.')
        if paused is not None:
            if not paused and not entry_enabled(account):
                raise ValueError('Enable LIVE trading to resume SELL.')
            db.execute('UPDATE neutral_grid_runs SET short_pause_origin=%s WHERE id=%s',
                       ('MANUAL' if paused else 'NONE', identity))
            journal(db, identity, 'SHORT_MANUAL_PAUSE', {'enabled': paused})
        else:
            clock = db.execute('SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint AS ms').fetchone()['ms']
            state = run['short_streak_state'] or {'startMs': clock}
            db.execute("""UPDATE neutral_grid_runs SET plan=jsonb_set(plan,'{config,sellStreakLimit}',%s),
                short_streak_state=%s WHERE id=%s""", (Jsonb(limit), Jsonb(state), identity))
            journal(db, identity, 'SHORT_STREAK_POLICY', {'limit': limit})
    return {'ok': True}


def supervise(worker, client, run, orders, opened):
    limit = run['plan']['config'].get('sellStreakLimit')
    origin = run['short_pause_origin']
    state = run['short_streak_state']
    if origin == 'PROTECTION':
        pass  # The opening freeze owns this pause; grid_neutral_freeze releases it.
    elif limit and origin != 'MANUAL':
        now = client._clock_ms()
        start = state.get('startMs', min(now, int(run['created_at'].timestamp() * 1000)))
        try:
            history = client.execution_history_window(run['symbol'], start_ms=start, end_ms=now)
            facts = [dict(o, role=f"CELL_{o['side'].upper()}" if o['kind'] == 'CELL' else o['kind'])
                     for o in orders if o['kind'] != 'ENTRY']
            fresh = projection(history, facts, client.exchange, start, now, opening_side='SELL')
            triggered = fresh['count'] >= limit or (state.get('triggered', False) and fresh['lastBuyMs'] <= state.get('lastBuyMs', -1))
            state = {'startMs': start, 'triggered': triggered, **fresh}
            origin = 'STREAK' if triggered else 'NONE'
        except Exception as exc:
            state = {**state, 'startMs': start, 'error': str(exc)}
            origin = 'STREAK'
    elif origin == 'STREAK':
        origin = 'NONE'
        state = {}
    if state != run['short_streak_state'] or origin != run['short_pause_origin']:
        with worker.database.connect() as db:
            db.execute('UPDATE neutral_grid_runs SET short_pause_origin=%s,short_streak_state=%s WHERE id=%s',
                       (origin, Jsonb(state), run['id']))
            if origin != run['short_pause_origin']:
                journal(db, run['id'], 'SHORT_STREAK_TRANSITION', {'origin': origin, **state})
    if origin == 'NONE':
        return origin
    for order in orders:
        if order['side'] != 'Sell' or order['kind'] != 'CELL' or order['status'] != 'OPEN' or order['cancel_sent']:
            continue
        fact = order_fact({**order, 'symbol': run['symbol']}, opened, run['plan'])
        if not fact:
            continue
        with worker.database.connect() as db:
            claimed = db.execute('''UPDATE neutral_grid_orders o SET cancel_sent=true,short_pause_cancel=true
                WHERE o.id=%s AND o.status='OPEN' AND NOT o.cancel_sent AND EXISTS (
                    SELECT 1 FROM neutral_grid_runs n WHERE n.id=o.run_id AND n.status='RUNNING'
                    AND n.short_pause_origin<>'NONE' FOR SHARE) RETURNING o.id''', (order['id'],)).fetchone()
            if not claimed:
                continue
            journal(db, run['id'], 'SHORT_PAUSE_CANCEL_SEND', {'orderId': str(order['id']), 'nativeId': fact['orderId']})
        from .grid_neutral import cancel_for_reconciliation
        cancel_for_reconciliation(worker, client, run, order, fact['orderId'])
    return origin
