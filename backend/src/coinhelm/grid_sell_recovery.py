"""Restore zero-fill cancelled SELL allocations under the worker run lock.

The cancelled attempt remains immutable history; one durable successor reserves
the same BUY slice. Partial/unknown executions do not authorize replacement.
"""
import uuid
from psycopg.types.json import Jsonb
from .grid_ledger import number
from .grid_buy_pause import exact_buy_fact


def initial_allocation_proven(client, symbol, order, rows):
    """Prove an unpaired initial SELL against the exact filled ENTRY and ledger.

    Count filled and cancelled allocations too: only replaced zero-fill attempts
    stop reserving their original slice. Never infer ownership from position size.
    """
    try:
        if any(str(r.get('run_id')) != str(symbol['run_id'])
               or r.get('symbol') != symbol['symbol']
               or r.get('cycle_number') != symbol['cycle_number'] for r in rows):
            return False
        entries = [r for r in rows if r.get('role') == 'ENTRY' and r.get('side') == 'Buy']
        if len(entries) != 1 or not entries[0].get('exchange_order_id'):
            return False
        entry = entries[0]
        initial = number(symbol['initial_market_quantity'], 'initial quantity')
        reserve = number(symbol['initial_tp_reserve_quantity'], 'TP reserve')
        if not 0 < reserve < initial or number(entry['quantity'], 'ENTRY quantity') != initial:
            return False
        allocations = [r for r in rows if r.get('role') == 'CELL_SELL'
                       and not r.get('paired_order_id')]
        own = [r for r in allocations if str(r['id']) == str(order['id'])]
        if len(own) != 1 or own[0].get('status') != 'CANCELLED' or own[0].get('manual_cancelled'):
            return False
        allocated = 0
        for r in allocations:
            qty = number(r.get('executed_quantity') or 0, 'replaced execution') if r.get('status')=='POST_ONLY_REPLACED' else number(r['quantity'], 'initial SELL allocation')
            if (qty < 0 or (qty == 0 and r.get('status')!='POST_ONLY_REPLACED') or r.get('side') != 'Sell' or r.get('source_fill_quantity') is not None
                    or r.get('extra_buy_batch_id')):
                return False
            allocated += qty
        if allocated != initial - reserve:
            return False
        response = client.order_history(symbol['symbol'], order_link_id=entry['order_link_id'])
        fact, filled = exact_buy_fact(entry, response.get('list') or [])
        return fact.get('orderStatus') == 'Filled' and filled == initial
    except (ValueError, TypeError, KeyError, ArithmeticError):
        return False


def queue_recovery(worker, client, symbol, order):
    if (getattr(client, 'exchange', '') not in {'BINANCE', 'BYBIT'}
            or symbol.get('status') != 'RUNNING'
            or not symbol.get('partial_buy_sells_enabled')
            or symbol.get('sell_strategy') != 'POSITION_AVERAGE'
            or order.get('manual_cancelled')
            or order.get('status') != 'CANCELLED'
            or order.get('role') != 'CELL_SELL' or order.get('side') != 'Sell'
            or order.get('reduce_only') is not True or order.get('post_only') is not True
            or not order.get('exchange_order_id') or order.get('extra_buy_batch_id')):
        return False
    initial = not order.get('paired_order_id') and order.get('source_fill_quantity') is None
    if not initial and (not order.get('paired_order_id') or order.get('source_fill_quantity') is None):
        return False
    if order.get('trading_retired'):
        return False
    rows = client.order_history(order['symbol'], order_link_id=order['order_link_id']).get('list') or []
    exact = [r for r in rows if str(r.get('orderId') or '') == str(order['exchange_order_id'])
             and r.get('orderLinkId') == order['order_link_id']
             and r.get('symbol') == order['symbol'] and r.get('side') == 'Sell']
    if len(exact) != 1:
        return False
    fact = exact[0]
    try:
        if (fact.get('orderStatus') != 'Cancelled' or fact.get('reduceOnly') is not True
                or fact.get('timeInForce') not in {'GTX', 'PostOnly'}
                or number(fact.get('qty'), 'cancelled quantity') != order['quantity']
                or number(order['quantity'], 'cancelled allocation') <= 0
                or number(fact.get('cumExecQty'), 'cancelled executions') != 0
                or number(fact.get('cumExecValue'), 'cancelled value') != 0):
            return False
    except (ValueError, TypeError):
        return False
    if initial:
        with worker.database.connect() as c:
            ledger = c.execute('''SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s
                AND cycle_number=%s AND (role='ENTRY' OR (role='CELL_SELL' AND paired_order_id IS NULL))''',
                (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchall()
        if not initial_allocation_proven(client, symbol, order, ledger):
            return False
    replacement_id = str(uuid.uuid4())
    link = worker._link(order['run_id'], order['symbol'], order['cycle_number'], 'S', order['level_index'])
    proof = Jsonb(dict(kind='SELL_CANCEL_RECOVERY', cancelledOrderId=str(order['id']),
                      cancelledExchangeOrderId=str(order['exchange_order_id'])))
    with worker.database.connect() as c:
        claimed = c.execute("""UPDATE grid_orders o SET status='POST_ONLY_REPLACED',updated_at=now()
            WHERE o.id=%s AND o.status='CANCELLED' AND EXISTS (
                SELECT 1 FROM grid_run_symbols s WHERE s.run_id=o.run_id AND s.symbol=o.symbol
                AND s.cycle_number=o.cycle_number AND s.status='RUNNING'
                AND s.cycle_generation=%s) RETURNING o.id""",
            (order['id'], symbol['cycle_generation'])).fetchone()
        if not claimed:
            return False
        c.execute("""INSERT INTO grid_orders(id,run_id,symbol,cycle_number,level_index,
            order_link_id,role,side,order_type,price,quantity,status,reduce_only,post_only,
            paired_order_id,source_fill_quantity,cell_min_net_usdt,buy_reentry_quote)
            SELECT %s,run_id,symbol,cycle_number,level_index,%s,role,side,order_type,price,
            quantity,'WAITING_POST_ONLY',reduce_only,post_only,paired_order_id,
            source_fill_quantity,cell_min_net_usdt,%s FROM grid_orders WHERE id=%s""",
            (replacement_id, link, proof, order['id']))
    return True


def submission_allowed(worker, client, symbol, order):
    """Fresh native inventory must cover this allocation and the original TP lot.

The existing final TP temporarily covers this slice too. Native reduce-only
admission and the normal final-TP supervisor redistribute it after acceptance.
"""
    if (order.get('buy_reentry_quote') or {}).get('kind') != 'SELL_CANCEL_RECOVERY':
        return True
    try:
        positions = client.position(symbol['symbol']).get('list') or []
        positions = [p for p in positions if p.get('symbol') == symbol['symbol']
                     and p.get('side') == 'Buy' and str(p.get('positionIdx')) == '0'
                     and number(p.get('size'), 'position') > 0]
        if len(positions) != 1:
            return False
        with worker.database.connect() as c:
            policy = c.execute("""SELECT status,cycle_generation,cycle_number FROM grid_run_symbols
                WHERE run_id=%s AND symbol=%s""", (symbol['run_id'], symbol['symbol'])).fetchone()
            rows = c.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s
                AND cycle_number=%s AND side='Sell' AND status IN
                ('NEW','SUBMITTED','PARTIALLY_FILLED','WAITING_POST_ONLY',
                 'SUBMISSION_UNCERTAIN','CANCEL_REQUESTED')""",
                (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchall()
        if (not policy or policy['status'] != 'RUNNING'
                or str(policy['cycle_generation']) != str(symbol['cycle_generation'])
                or policy['cycle_number'] != symbol['cycle_number']):
            return False
        own = [r for r in rows if str(r['id']) == str(order['id'])]
        if len(own) != 1 or own[0]['status'] != 'WAITING_POST_ONLY' or own[0].get('exchange_order_id'):
            return False
        by_id = {str(r['exchange_order_id']): r for r in rows if r.get('exchange_order_id')}
        native = client.open_orders_for_symbol(symbol['symbol']).get('list') or []
        remaining = {}
        for fact in native:
            if fact.get('side') != 'Sell':
                continue
            local = by_id.get(str(fact.get('orderId') or ''))
            if (not local or fact.get('symbol') != symbol['symbol']
                    or fact.get('orderLinkId') != local['order_link_id']
                    or fact.get('reduceOnly') is not True):
                return False
            leaves = number(fact.get('leavesQty'), 'remaining SELL')
            if not 0 <= leaves <= number(local['quantity'], 'owned SELL quantity'):
                return False
            remaining[str(local['id'])] = leaves
        committed = number(order['quantity'], 'recovery quantity')
        if committed <= 0:
            return False
        for row in rows:
            if row['role'] != 'CELL_SELL' or str(row['id']) == str(order['id']):
                continue
            if row['status'] in {'SUBMISSION_UNCERTAIN', 'CANCEL_REQUESTED'}:
                return False
            if row['status'] != 'WAITING_POST_ONLY' and str(row['id']) not in remaining:
                return False
            committed += remaining.get(str(row['id']), number(row['quantity'], 'pending SELL'))
        reserve = number(symbol['initial_tp_reserve_quantity'], 'TP reserve')
        return reserve > 0 and committed + reserve <= number(positions[0]['size'], 'position')
    except (ValueError, TypeError, KeyError):
        return False
