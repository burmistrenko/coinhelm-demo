"""Complete current-cycle cash evidence; no native or journal writes."""
from collections import defaultdict
from decimal import Decimal
from .grid_ledger import Scope, normalize_execution, number, integer
from .exchange.grid_close import cycle_cash

ZERO = Decimal(0)


def position_identity(p):
    return tuple(str(p.get(k, '')) for k in
                 ('symbol', 'side', 'positionIdx', 'size', 'avgPrice', 'updatedTime', 'updateTime', 'seq'))


def cash_snapshot(client, scope, cycle, orders, position):
    if (not position or position.get('symbol') != scope.symbol or position.get('side') != 'Buy'
            or str(position.get('positionIdx')) != '0' or number(position.get('size'), 'size') <= 0):
        raise ValueError('To evaluate, you need a confirmed open one-way LONG position.')
    entries = [o for o in orders if o['role'] == 'ENTRY' and o.get('exchange_order_id')]
    if len(entries) != 1 or not entries[0].get('order_link_id'):
        raise ValueError('The initial entry of the current cycle is not confirmed.')
    entry = entries[0]
    facts = client.order_history(scope.symbol, order_link_id=entry['order_link_id']).get('list') or []
    exact = [r for r in facts if str(r.get('orderId')) == str(entry['exchange_order_id'])
             and r.get('orderLinkId') == entry['order_link_id'] and r.get('symbol') == scope.symbol
             and r.get('side') == 'Buy' and r.get('orderStatus') == 'Filled'
             and number(r.get('cumExecQty'), 'entry quantity') == number(entry['quantity'], 'entry quantity')]
    if len(exact) != 1:
        raise ValueError('The exchange has not confirmed the exact initial entry of the cycle.')
    start, end = integer(exact[0].get('createdTime'), 'entry time'), client._clock_ms()
    history = client.execution_history_window(scope.symbol, start_ms=start, end_ms=end)
    if history.get('historyComplete') is not True or not isinstance(history.get('list'), list):
        raise ValueError('Incomplete execution history of the current cycle.')
    owned = {str(o['exchange_order_id']): o for o in orders if o.get('exchange_order_id')}
    if len(owned) != sum(bool(o.get('exchange_order_id')) for o in orders):
        raise ValueError('Cannot unambiguously attribute cycle orders.')
    unique = {}
    amounts = defaultdict(lambda: ZERO)
    for row in history['list']:
        e = normalize_execution(scope, row)
        if (e.order_id not in owned or e.execution_id in unique or not start <= e.time_ms <= end
                or e.side != str(owned[e.order_id]['side']).upper()):
            raise ValueError('History contains extraneous or repeated fills.')
        unique[e.execution_id] = e
        amounts[e.order_id] += e.quantity
    for identity, order in owned.items():
        expected = number(order['quantity'], 'quantity') if str(order['status']).startswith('FILLED') else number(order.get('executed_quantity') or '0', 'executed quantity')
        if not expected <= amounts[identity] <= number(order['quantity'], 'quantity'):
            raise ValueError('The history of confirmed executions is incomplete.')
    if amounts[str(entry['exchange_order_id'])] != number(entry['quantity'], 'entry quantity'):
        raise ValueError('The initial entry history is incomplete.')
    quantity = average = ZERO
    for e in sorted(unique.values(), key=lambda e: (e.time_ms, e.sequence or 0, e.execution_id)):
        if e.side == 'BUY':
            average = (quantity * average + e.quote_quantity) / (quantity + e.quantity)
            quantity += e.quantity
        else:
            quantity -= e.quantity
            if quantity < 0:
                raise ValueError('The history goes beyond the LONG cycle.')
    if quantity != number(position['size'], 'size') or abs(average - number(position['avgPrice'], 'average')) > number(cycle['tick_size'], 'tick'):
        raise ValueError('Cycle fills do not reconcile with the current position quantity or average entry price.')
    result = cycle_cash(client, scope, history['list'], unique, position, start, end)
    fresh = [p for p in client.position(scope.symbol).get('list', []) if number(p.get('size'), 'size') > 0]
    if len(fresh) != 1 or position_identity(fresh[0]) != position_identity(position):
        raise ValueError('The position changed during reconciliation; update the calculation.')
    if any(integer(fresh[0][k], 'position time') > end for k in ('updatedTime', 'updateTime') if fresh[0].get(k) not in (None, '')):
        raise ValueError('The position is newer than the execution history; update the calculation.')
    return dict(result, start=start, end=end)


def current_cycle_cash(repository, client, cycle, account_id, position):
    keys = (cycle['run_id'], cycle['symbol'], cycle['cycle_number'])
    with repository.database.connect() as db:
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', keys).fetchall()
        pairs = db.execute('SELECT sell_order_id,sell_link_id,sell_quantity FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND cycle_generation=%s AND sell_order_id IS NOT NULL',
                           (*keys, cycle['cycle_generation'])).fetchall()
    known = {str(o['exchange_order_id']) for o in orders if o.get('exchange_order_id')}
    for p in pairs:
        if str(p['sell_order_id']) not in known:
            orders.append(dict(role='RECOVERY_SELL', side='Sell', exchange_order_id=p['sell_order_id'],
                order_link_id=p['sell_link_id'], quantity=p['sell_quantity'], executed_quantity='0', status='PAIR_HISTORY'))
            known.add(str(p['sell_order_id']))
    scope = Scope(client.exchange, str(account_id), str(keys[0]), keys[1], int(keys[2]))
    result = cash_snapshot(client, scope, cycle, orders, position)
    with repository.database.connect() as db:
        current = db.execute('SELECT cycle_generation FROM grid_run_symbols WHERE run_id=%s AND symbol=%s AND cycle_number=%s', keys).fetchone()
    if not current or str(current['cycle_generation']) != str(cycle['cycle_generation']):
        raise ValueError('The cycle has changed; update the calculation.')
    return result
