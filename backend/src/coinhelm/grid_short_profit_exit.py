"""Profitable adverse-grid exit using the shared cash ledger and FOK policy."""

from decimal import Decimal

from psycopg.types.json import Jsonb

from .grid_adaptive_ladder import step_size
from .grid_downside_protection import exit_limit
from .grid_ledger import Scope
from .grid_cycle_economics import _position_key
from .grid_neutral_economics import neutral_market_close_quote


REASON = 'GRID_UPSIDE_PROTECTION'


def quote(worker, client, run, orders, data, *, closing=False):
    from .grid_neutral import TERMINAL, fee_facts, native_position, number

    config = run['plan']['config']
    trigger = number(run['plan']['prices'][-1]) + 2 * step_size([{'price': p} for p in run['plan']['prices']])
    result = {'triggerPrice': str(trigger), 'status': 'WAITING_PRICE'}
    if not closing and number(data['markPrice']) < trigger:
        return result
    if not closing and any(o['kind'] == 'CELL' and o['side'] == 'Sell' and o['status'] not in TERMINAL for o in orders):
        return {**result, 'status': 'WAITING_SELLS'}
    fee = fee_facts(client, config, run['trading_mode'])
    position, signed = native_position(client, run['symbol'])
    if _position_key(position, signed) != _position_key(data['position'], -number(data['position']['size'])):
        raise ValueError('The position changed before the profitable close was calculated.')
    taker = max(number(fee['takerFeeRate']), number(run['plan']['takerFeeRate']))
    scope = Scope(run['exchange'], str(run['exchange_connection_id']), str(run['id']), run['symbol'], run['short_cycle_number'])
    preview = neutral_market_close_quote(scope, {**run, 'planned_taker_rate': str(taker)}, orders, client, run['trading_mode'])
    minimum = number(run['plan']['budget']) * number(config.get('upsideProfitBufferPct', 0)) / 100
    q = number(preview['quantity'])
    if q <= 0:
        return {**result, 'status': 'FLAT'}
    avg = number(data['position']['avgPrice'])
    mark = number(data['markPrice'])
    net_mark = Decimal(preview['gridProfitUsdt']) + q * (avg - mark)
    cap, estimate = exit_limit(net_mark, q, mark, taker, number(run['plan']['priceTick']), minimum, direction=-1)
    book = client.orderbook(run['symbol'], limit=50)
    remaining = q
    last = Decimal(0)
    for raw in book.get('a', []):
        price, volume = map(number, raw[:2])
        if price <= 0 or volume < 0 or price < last:
            raise ValueError('The exchange has not confirmed a correctly ordered ASK order book.')
        last = price
        if price > cap:
            break
        remaining -= min(remaining, volume)
        if remaining == 0:
            break
    result.update(limitPrice=str(cap), quantity=str(q), minimumNetUsdt=str(minimum),
                  minimumExitNetUsdt=str(estimate), estimatedFullCloseNetUsdt=str(preview['totalNetUsdt']),
                  status='READY' if remaining == 0 and Decimal(preview['totalNetUsdt']) > minimum else 'WAITING_NET')
    fresh, qty = native_position(client, run['symbol'])
    if _position_key(fresh, qty) != _position_key(position, signed):
        raise ValueError('The position changed during the calculation of a profitable close.')
    return result


def supervise(worker, client, run, orders, data):
    from .grid_neutral import journal

    if not run['plan']['config'].get('upsideProtectionEnabled'):
        return False
    try:
        proof = quote(worker, client, run, orders, data)
    except Exception as exc:
        proof = {'status': 'UNCONFIRMED', 'message': str(exc)}
    with worker.database.connect() as db:
        db.execute('UPDATE neutral_grid_runs SET short_profit_exit_state=%s WHERE id=%s', (Jsonb(proof), run['id']))
        if proof['status'] != 'READY':
            return False
        triggered = db.execute("""UPDATE neutral_grid_runs SET status='STOPPING',exit_mode='CLOSE',
            short_restart_requested=true,protection_trigger=%s,stop_when_flat=false WHERE id=%s
            AND status='RUNNING' AND plan->'config'->>'upsideProtectionEnabled'='true' RETURNING id""",
            (Jsonb({'reason': REASON, 'side': 'SHORT', 'markPrice': data['markPrice'], **proof}), run['id'])).fetchone()
        if triggered:
            journal(db, run['id'], REASON, proof)
    return bool(triggered)


def set_policy(database, account, policy):
    from .grid_neutral import journal
    with database.connect() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(policy.run_id),))
        changed = db.execute("""UPDATE neutral_grid_runs SET plan=jsonb_set(jsonb_set(plan,
            '{config,upsideProtectionEnabled}',%s),'{config,upsideProfitBufferPct}',%s)
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s AND status='RUNNING'
            AND plan->>'gridType'='SHORT' RETURNING id""",
            (Jsonb(policy.enabled), Jsonb(str(policy.buffer_pct)), policy.run_id, account['user_id'], account['id'])).fetchone()
        if not changed:
            raise ValueError('The protection setting or SHORT cycle has changed.')
        journal(db, policy.run_id, 'SHORT_PROFIT_EXIT_POLICY', {'enabled': policy.enabled, 'bufferPct': str(policy.buffer_pct)})
    return {'ok': True}
