"""Exact owned lots for restoration and the completed-cycle ledger. Read only."""
from decimal import Decimal

from .grid_ledger import Binding, LedgerError, Scope, normalize_execution, number, rebuild


def orders_with_pair_sells(database, symbol, orders):
    """Expose persisted pair SELL identities to shared cash proof, without PnL."""
    with database.connect() as c:
        pairs = c.execute('SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND cycle_generation=%s AND sell_order_id IS NOT NULL',
                          (*extra_scope(symbol), symbol['cycle_generation'])).fetchall()
    result = list(orders)
    for p in pairs:
        buys = [o for o in orders if str(o.get('extra_buy_batch_id')) == str(p['batch_id'])]
        if len(buys) != 1:
            raise ValueError('Ambiguous ownership of the original BUY pair.')
        result.append(dict(id='pair:'+str(p['id']), exchange_order_id=p['sell_order_id'],
            order_link_id=p['sell_link_id'], role='CELL_SELL', side='Sell', quantity=p['sell_quantity'],
            paired_order_id=buys[0]['id'], status='PAIR_HISTORY', price=p['sell_price'],
            trading_retired=True))
    return result


def extra_scope(symbol):
    return symbol['run_id'], symbol['symbol'], symbol['cycle_number']


def bindings(scope, orders, pairs):
    local = {str(o['id']): o for o in orders}
    entries = [o for o in orders if o['role'] == 'ENTRY' and o.get('exchange_order_id')]
    if len(entries) != 1:
        raise LedgerError('No unique original ENTRY order was found for the cycle.')
    result = []
    for o in orders:
        if not o.get('exchange_order_id'):
            continue
        source = None
        if o['role'] == 'CELL_SELL':
            parent = local.get(str(o.get('paired_order_id'))) if o.get('paired_order_id') else entries[0]
            if not parent or parent['role'] not in {'ENTRY', 'CELL_BUY'} or not parent.get('exchange_order_id'):
                raise LedgerError('SELL does not have an exact initial BUY.')
            source = str(parent['exchange_order_id'])
        result.append(Binding(scope, str(o['exchange_order_id']), o['role'], source))
    for p in pairs:
        if not p.get('sell_order_id'):
            continue
        buys = [o for o in orders if str(o.get('extra_buy_batch_id')) == str(p['batch_id'])]
        if len(buys) != 1 or not buys[0].get('exchange_order_id'):
            raise LedgerError('The initial BUY of the rescue sale has not been confirmed.')
        result.append(Binding(scope, str(p['sell_order_id']), 'RECOVERY_SELL', str(buys[0]['exchange_order_id'])))
    return result


def snapshot(database, client, symbol, position):
    with database.connect() as c:
        run = c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s', (symbol['run_id'],)).fetchone()
        orders = c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                           (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchall()
        pairs = c.execute('SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND cycle_generation=%s',
                          (symbol['run_id'], symbol['symbol'], symbol['cycle_number'], symbol['cycle_generation'])).fetchall()
    scope = Scope(client.exchange, str(run['exchange_connection_id']), str(symbol['run_id']), symbol['symbol'], symbol['cycle_number'])
    owned = bindings(scope, orders, pairs)
    entry = next(o for o in orders if o['role'] == 'ENTRY' and o.get('exchange_order_id'))
    history = client.order_history(symbol['symbol'], order_link_id=entry['order_link_id']).get('list')
    if not isinstance(history, list):
        raise ValueError('The original entry history is not verified.')
    exact = [o for o in history if str(o.get('orderId')) == str(entry['exchange_order_id'])
             and o.get('orderLinkId') == entry['order_link_id'] and o.get('symbol') == symbol['symbol']
             and o.get('side') == 'Buy' and o.get('orderStatus') == 'Filled'
             and number(o.get('cumExecQty'), 'ENTRY quantity') == number(entry['quantity'], 'ENTRY quantity')]
    if len(exact) != 1:
        raise ValueError('We need an accurate history of the first entry; restoration does not reset the old accounting.')
    start, end = int(exact[0]['createdTime']), client._clock_ms()
    raw = client.execution_history_window(symbol['symbol'], start_ms=start, end_ms=end)
    if raw.get('historyComplete') is not True or not isinstance(raw.get('list'), list):
        raise ValueError('Incomplete execution history of the original cycle.')
    executions = [normalize_execution(scope, r) for r in raw['list']]
    if any(not start <= e.time_ms <= end for e in executions):
        raise ValueError('The history contains executions outside the requested period.')
    ledger = rebuild(scope, executions, owned, history_complete=True, started_flat=True,
                     one_way_confirmed=(position.get('side') == 'Buy' and str(position.get('positionIdx')) == '0'))
    unique = {e.execution_id: e for e in executions}
    entry_qty = sum((e.quantity for e in unique.values() if e.order_id == str(entry['exchange_order_id'])), Decimal(0))
    if entry_qty != number(entry['quantity'], 'ENTRY quantity'):
        raise ValueError('The history of the first entry is incomplete.')
    for o in orders:
        if not o.get('exchange_order_id'):
            continue
        observed = sum((e.quantity for e in unique.values() if e.order_id == str(o['exchange_order_id'])), Decimal(0))
        expected = (number(o['quantity'], 'filled quantity') if str(o['status']).startswith('FILLED')
                    else number(o.get('executed_quantity') or 0, 'executed quantity'))
        if observed < expected or observed > number(o['quantity'], 'quantity'):
            raise ValueError('The history of confirmed cell executions is incomplete.')
    # Independently reconstruct native average-cost inventory (virtual source
    # lots intentionally use a different cost basis after an owned SELL).
    quantity, average = Decimal(0), Decimal(0)
    for e in sorted(unique.values(), key=lambda e: (e.time_ms, e.sequence or 0, e.execution_id)):
        if e.side == 'BUY':
            average = (quantity * average + e.quote_quantity) / (quantity + e.quantity)
            quantity += e.quantity
        else:
            quantity -= e.quantity
    tick = number(symbol['tick_size'], 'tick')
    if quantity != number(position['size'], 'position') or abs(average - number(position['avgPrice'], 'average')) > tick:
        raise ValueError('Cycle history does not explain current volume or position average.')
    by_native = {str(o['exchange_order_id']): o for o in orders if o.get('exchange_order_id')}
    sources = {}
    for lot in ledger.lots:
        if not lot.quantity:
            continue
        local = by_native[lot.buy_order_id]
        source = sources.setdefault(lot.buy_order_id, dict(orderId=str(local['id']), nativeOrderId=lot.buy_order_id,
            quantity=Decimal(0), feeByAsset={}, fillFees=[dict(asset=e.fee_asset, fee=str(e.fee), quantity=str(e.quantity))
                for e in unique.values() if e.order_id == lot.buy_order_id and e.side == 'BUY']))
        source['quantity'] += lot.quantity
        for asset, amount in lot.fees.items():
            source['feeByAsset'][asset] = source['feeByAsset'].get(asset, Decimal(0)) + amount
    if sum((s['quantity'] for s in sources.values()), Decimal(0)) != quantity:
        raise ValueError('The balances of the original acquisitions do not match.')
    return list(sources.values()), orders
