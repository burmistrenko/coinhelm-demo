"""Session-wide protection for account-bound SHORT runs."""

from decimal import Decimal
from uuid import uuid4

from psycopg.types.json import Jsonb

from .grid_cycle_economics import completed_flat_cycle_cash
from .grid_ledger import Scope
from .grid_neutral_economics import neutral_market_close_quote
from .grid_session_profit import evaluate


def assign(db, account, plan, predecessor=None):
    if predecessor is not None:
        return predecessor['short_session_id']
    active = db.execute('''SELECT s.id,s.settings FROM short_grid_sessions s JOIN neutral_grid_runs n ON n.short_session_id=s.id
        WHERE s.user_id=%s AND s.exchange_connection_id=%s AND n.status<>'STOPPED' LIMIT 1''',
        (account['user_id'], account['id'])).fetchone()
    settings = {k: v for k, v in plan['config'].items() if k.startswith('session')}
    if active:
        if active['settings'].get('sessionProfitProtectionEnabled') and not plan['stopLossEnabled']:
            raise ValueError('Profit protection is enabled in the current SHORT session. Specify Stop Loss.')
        return active['id']
    identity = uuid4()
    db.execute('INSERT INTO short_grid_sessions(id,user_id,exchange_connection_id,settings) VALUES(%s,%s,%s,%s)',
               (identity, account['user_id'], account['id'], Jsonb(settings)))
    return identity


def millis(value):
    return int(value.timestamp() * 1000)


def value(worker, client, run, rows):
    total = Decimal(0)
    risk = Decimal(0)
    with worker.database.connect() as db:
        for item in rows:
            orders = db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s', (item['id'],)).fetchall()
            if not any(o['executed_quantity'] > 0 for o in orders):
                if item['status'] == 'STOPPED' and all(o['status'] in {'CANCELLED', 'REJECTED'} for o in orders):
                    continue
                raise ValueError('We are waiting for confirmed executions of the SHORT session.')
            scope = Scope(run['exchange'], str(run['exchange_connection_id']), str(item['id']), item['symbol'], item['short_cycle_number'])
            if item['status'] == 'STOPPED':
                result = completed_flat_cycle_cash(scope, orders, client, start_ms=millis(item['created_at']),
                                                   end_ms=millis(item['short_cycle_closed_at']))
                net = result['full_cycle_net_usdt']
            else:
                if item['stop_loss_pct'] is None or item['plan'].get('plannedStopRiskUsdt') is None:
                    raise ValueError('We are expecting a confirmed Stop Loss risk for all coins of the SHORT session.')
                result = neutral_market_close_quote(scope, {**item, 'planned_taker_rate': item['plan']['takerFeeRate']},
                                                    orders, client, run['trading_mode'])
                net = result['totalNetUsdt']
                risk += Decimal(item['plan']['plannedStopRiskUsdt'])
            if net is None:
                raise ValueError('We are expecting NET and funding of all coins of the SHORT session.')
            total += Decimal(net)
    return total, risk


def supervise(worker, client, run):
    from .grid_neutral import journal

    session_id = run['short_session_id']
    if session_id is None:
        return False
    with worker.database.connect() as db:
        session = db.execute('SELECT * FROM short_grid_sessions WHERE id=%s', (session_id,)).fetchone()
        settings = session['settings']
        if not settings.get('sessionProfitProtectionEnabled'):
            return False
        rows = db.execute('SELECT * FROM neutral_grid_runs WHERE short_session_id=%s ORDER BY id', (session_id,)).fetchall()
    live = [row for row in rows if row['status'] != 'STOPPED']
    if not live or live[0]['id'] != run['id'] or any(row['status'] not in {'RUNNING', 'POSITION_ONLY'} for row in live):
        return False
    try:
        total, risk = value(worker, client, run, rows)
    except Exception as exc:
        with worker.database.connect() as db:
            db.execute('UPDATE short_grid_sessions SET protection=protection || %s WHERE id=%s',
                       (Jsonb({'status': 'UNCONFIRMED', 'message': str(exc)}), session_id))
        return False
    state = session['protection']
    risk = max(risk, Decimal(state.get('riskUsdt', '0')))
    peak, floor, armed, enough = evaluate(total, risk, Decimal(state['peakUsdt']) if 'peakUsdt' in state else None,
        settings['sessionProfitActivationRiskPct'], settings['sessionProfitRetainPeakPct'],
        settings['sessionProfitMaxGivebackRiskPct'], settings.get('sessionEnoughProfitUsdt'))
    keep = enough and not state.get('enoughTriggered')
    close = armed and total <= floor and not keep
    proof = {'status': 'READY', 'riskUsdt': str(risk), 'currentUsdt': str(total), 'peakUsdt': str(peak),
             'floorUsdt': str(floor) if armed else None, 'armed': armed, 'enoughTriggered': bool(state.get('enoughTriggered'))}
    with worker.database.connect() as db:
        if not db.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked', (str(run['exchange_connection_id']),)).fetchone()['locked']:
            return False
        for item in live:
            if item['id'] == run['id']:
                continue  # The monitor already owns this run on its outer connection.
            if not db.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked', (str(item['id']),)).fetchone()['locked']:
                return False
        current = db.execute('SELECT * FROM neutral_grid_runs WHERE short_session_id=%s ORDER BY id FOR UPDATE', (session_id,)).fetchall()
        if current != rows:
            return False
        targets = [item for item in live if close or (keep and item['status'] == 'RUNNING')]
        for item in targets:
            reason = 'ENOUGH_PROFIT' if keep else 'SESSION_PROTECTION'
            db.execute("""UPDATE neutral_grid_runs SET status='STOPPING',exit_mode=%s,short_restart_requested=false,
                stop_when_flat=false,protection_trigger=%s WHERE id=%s""",
                ('KEEP_POSITION' if keep else 'CLOSE', Jsonb({'reason': reason, **proof}), item['id']))
            journal(db, item['id'], reason, proof)
        if keep and targets:
            proof['enoughTriggered'] = True
        db.execute('UPDATE short_grid_sessions SET protection=%s WHERE id=%s', (Jsonb(proof), session_id))
    return bool(targets)
