"""Quote and restore a Grid from confirmed retained SHORT inventory."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from .exchange.grid_margin import risk_facts, stable
from .grid_margin_return import MINIMUM_TARGET, calculate
from .grid_neutral import (TERMINAL, entry_account, fee_facts, journal, native_position,
                           number, require_entry, seed_cells, text)
from .grid_neutral_portfolio import spendable
from .grid_neutral_protection import observe
from .grid_short import is_short, plan_short
from .multi_grid import _free_usdt


def retained(db, account, identity, *, lock=False):
    query = '''SELECT * FROM neutral_grid_runs WHERE id=%s AND user_id=%s
        AND exchange_connection_id=%s AND status='POSITION_ONLY' '''
    run = db.execute(query + ('FOR UPDATE' if lock else ''), (identity, account['user_id'], account['id'])).fetchone()
    if not run or not is_short(run['plan']):
        raise ValueError('Grid restoration requires a retained SHORT position on the selected account.')
    orders = db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s', (identity,)).fetchall()
    if not orders or any(o['status'] not in TERMINAL or o['pending_price'] is not None for o in orders):
        raise ValueError('First, wait for all SHORT orders to be confirmed.')
    entry = next((o for o in orders if o['kind'] == 'ENTRY' and o['executed_quantity'] > 0), None)
    if not entry or not entry['avg_price'] or entry['avg_price'] <= 0:
        raise ValueError('The first SHORT entry was not confirmed.')
    return run, orders, entry


def prepare(worker, account, run, orders, entry):
    from .grid_directional_strategy import paired
    if paired(run['plan']):
        raise ValueError('Restoring pairs from the combined balance is blocked: confirmed volumes and prices of each pair are needed.')
    if run.get('retained_tp_mode','SOFTWARE')!='SOFTWARE' or run.get('cycle_native_tp_enabled'):
        raise ValueError('Grid restoration with an exchange TP is blocked. A separate confirmed TP cancellation and protection-mode change are required first.')
    config = {**run['plan']['config'], 'entryPrice': None, 'takeProfitPct': text(run['take_profit_pct']) if run['take_profit_pct'] is not None else None,
              '_tpReferencePolicy':run['plan'].get('tpReferencePolicy','LEGACY'),
              '_takeProfitReference':run['plan'].get('takeProfitReference','ENTRY'),
              '_budgetAllocation':run['plan'].get('budgetAllocation','LEGACY'),
              '_tpCellIncluded':run['plan']['config'].get('_tpCellIncluded',False),
              'stopLossPct': text(run['stop_loss_pct']) if run['stop_loss_pct'] is not None else None,
              'autoMarginEnabled': run['auto_margin_enabled']}
    symbol = run['symbol']
    with worker._client(str(account['user_id']), connection_id=str(account['id'])) as client:
        client.assert_neutral_environment(account['trading_mode'])
        client._neutral_portfolio_reader = True
        admission = client.neutral_admission(symbol)
        position, signed = native_position(client, symbol)
        expected = sum(o['executed_quantity'] * (1 if o['side'] == 'Buy' else -1) for o in orders)
        if (signed >= 0 or signed != expected or client.neutral_open_orders(symbol).get('list') != []
                or admission.get('marginMode') != 'ISOLATED_MARGIN' or admission.get('openingAllowed') is not True
                or number(admission.get('leverage')) != number(config['leverage'])):
            raise ValueError('The exchange has not confirmed the retained SHORT position, leverage or absence of orders.')
        instrument = client.instrument_info(symbol)['list'][0]
        fees = fee_facts(client, config, account['trading_mode'])
        available = spendable(worker.database, account['id'], _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'),
                              exclude_run=run['id'], ordinary=True,client=client)
        config = {**config, '_pairClosePolicy': run['plan'].get('pairClosePolicy','LEGACY')}
        plan = plan_short(config, instrument, {}, fees, available, fill_price=number(position['avgPrice']),
                          held_quantity=-signed, protection_entry=entry['avg_price'],protection_tp_reference=number(run['plan']['takeProfitReferencePrice']) if run['plan'].get('takeProfitReference')=='LAST_BUY' else None,
                          protection_take_profit=number(run['plan']['automaticTakeProfitPrice'])
                          if run['take_profit_pct'] is None and run['plan'].get('automaticTakeProfitPrice') is not None else None)
        avg = number(position['avgPrice'])
        protection = observe({**run, 'plan': plan}, position, signed, number(position['markPrice']), short_entry=entry['avg_price'])
        if not protection or protection['status'] != 'ARMED' or protection['reason']:
            raise ValueError('First, wait for confirmation of valid TP and SL.')
        proposed = [{'side': 'Sell', 'price': price, 'leavesQty': plan['quantity'], 'reduceOnly': False,
                     'orderType': 'Limit', 'orderStatus': 'New', 'orderId': f'proposal-{index}'}
                    for index, price in enumerate(plan['prices'][plan['centerIndex'] + 1:])]
        risk = risk_facts(client, symbol, position, instrument, number(fees['takerFeeRate']))
        projected = calculate(position, instrument, risk, proposed, fees['takerFeeRate'], target_pct=MINIMUM_TARGET)
        if (number(projected['distanceWithCurrentCollateralPct']) < MINIMUM_TARGET
                or number(projected['reserveUsdt']) > number(plan['budget'])):
            raise ValueError('The SELL ladder requires a confirmed buffer before liquidation of 3%.')
        fresh, qty = native_position(client, symbol)
        if (qty != signed or number(fresh['avgPrice']) != avg or not stable(fresh, risk)
                or number(fresh['markPrice']) > number(projected['adverseMark'])
                or client.neutral_open_orders(symbol).get('list') != []):
            raise ValueError('The position or orders changed during calculation.')
    plan.update(exchange=account['exchange'], tradingMode=account['trading_mode'], restoreRunId=str(run['id']),
                retainedAverage=text(avg), retainedQuantity=text(-signed))
    return plan


def restore(worker, account, identity, quote_id=None):
    with worker.database.connect() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        if quote_id is not None:
            db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(identity),))
            require_entry(entry_account(db, account['id'], lock=True))
        run, orders, entry = retained(db, account, identity, lock=quote_id is not None)
        plan = prepare(worker, account, run, orders, entry)
        if quote_id is None:
            quote_id = str(uuid4())
            db.execute('INSERT INTO neutral_grid_quotes(id,user_id,exchange_connection_id,plan) VALUES(%s,%s,%s,%s)',
                       (quote_id, account['user_id'], account['id'], Jsonb(plan)))
            return {'quoteId': quote_id, 'plan': plan}
        quoted = db.execute('''SELECT plan FROM neutral_grid_quotes WHERE id=%s AND user_id=%s AND exchange_connection_id=%s
            FOR UPDATE''', (quote_id, account['user_id'], account['id'])).fetchone()
        if not quoted or quoted['plan'] != plan:
            raise ValueError('Recovery calculation is outdated. Calculate the grid again.')
        db.execute('DELETE FROM neutral_grid_quotes WHERE id=%s', (quote_id,))
        plan.pop('restoreRunId')
        leg = max(o['leg'] for o in orders)
        next_initial_leg = leg + (2 if leg % 2 == 0 else 1)
        db.execute("UPDATE neutral_grid_runs SET status='RUNNING',plan=%s,error_text=NULL WHERE id=%s",
                   (Jsonb(plan), identity))
        seed_cells(db, identity, plan, plan['centerIndex'], leg=next_initial_leg)
        journal(db, identity, 'SHORT_RESTORED', plan)
    return {'ok': True}


def admit_opening(worker, client, run):
    """Renew the complete restored opening portfolio before each new SELL."""
    position, quantity = native_position(client, run['symbol'])
    with worker.database.connect() as db:
        orders = db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s', (run['id'],)).fetchall()
    expected = sum(o['executed_quantity'] * (1 if o['side'] == 'Buy' else -1) for o in orders)
    if quantity >= 0 or quantity != expected:
        raise RuntimeError('Reinstated SELL orders are awaiting accurate position reconciliation.')
    opened = client.neutral_open_orders(run['symbol']).get('list')
    if not isinstance(opened, list):
        raise RuntimeError('The exchange did not confirm the orders of the restored SHORT.')
    by_id = {str(o['exchange_order_id']): o for o in orders if o['exchange_order_id']}
    from .grid_neutral import order_fact
    for row in opened:
        order = by_id.get(str(row['orderId']))
        if not order or not order_fact({**order, 'symbol': run['symbol']}, [row], run['plan']):
            raise RuntimeError('A request was found outside of the confirmed recovery.')
    proposal = [*opened]
    required = number('0')
    fees = fee_facts(client, run['plan']['config'], run['trading_mode'])
    taker = max(number(fees['takerFeeRate']), number(run['plan']['takerFeeRate']))
    for order in orders:
        if order['kind'] != 'CELL' or order['side'] != 'Sell' or order['status'] != 'WAITING':
            continue
        proposal.append({'side': 'Sell', 'price': str(order['price']), 'leavesQty': str(order['quantity']),
                         'orderId': str(order['id']), 'reduceOnly': False, 'orderType': 'Limit', 'orderStatus': 'New'})
        required += order['quantity'] * order['price'] * (1 / number(run['plan']['leverage']) + 2 * taker)
    instrument = client.instrument_info(run['symbol'])['list'][0]
    risk = risk_facts(client, run['symbol'], position, instrument, taker)
    projected = calculate(position, instrument, risk, proposal, taker, target_pct=MINIMUM_TARGET)
    available = spendable(worker.database, run['exchange_connection_id'], _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'),
                          exclude_run=run['id'], ordinary=True,client=client)
    fresh, signed = native_position(client, run['symbol'])
    if (number(projected['distanceWithCurrentCollateralPct']) < MINIMUM_TARGET
            or number(projected['reserveUsdt']) > number(run['plan']['budget']) or available is None or available < required
            or signed != quantity or not stable(fresh, risk) or number(fresh['markPrice']) > number(projected['adverseMark'])):
        raise RuntimeError('Reinstated SELL orders are awaiting liquidation buffer and confirmed funds.')
