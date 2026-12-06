"""Read-only active Bybit cycle economics. Never a trading signal."""
from decimal import Decimal, localcontext

from .grid_ledger import Binding, LedgerError, Scope, integer, normalize_execution, number, rebuild
from .exchange.bybit import BybitError


def working_cycle_economics(scope: Scope, cycle: dict, client, *, end_ms: int) -> dict:
    if scope.exchange != 'BYBIT' or not cycle.get('cycle_generation'):
        raise LedgerError('Exact Bybit cycle generation required')
    orders = cycle['orders']
    entries = [o for o in orders if o.get('role') == 'ENTRY' and o.get('exchange_order_id')]
    if len(entries) != 1 or not str(entries[0].get('status', '')).startswith('FILLED'):
        raise LedgerError('Exact filled ENTRY required')
    entry = entries[0]
    exact = [o for o in client.order_history(scope.symbol, order_link_id=entry['order_link_id']).get('list', [])
             if str(o.get('orderId')) == str(entry['exchange_order_id'])
             and o.get('symbol') == scope.symbol and o.get('side') == 'Buy']
    if len(exact) != 1:
        raise LedgerError('Exchange ENTRY time unconfirmed')
    start = integer(exact[0]['createdTime'], 'ENTRY time')
    if start > end_ms:
        raise LedgerError('Invalid cycle interval')
    before = _position(client, scope.symbol)
    if integer(before['updatedTime'], 'position update') > end_ms:
        raise LedgerError('Position newer than execution cutoff')
    local = {str(o['id']): o for o in orders}
    bindings = []
    for o in orders:
        if not o.get('exchange_order_id'):
            continue
        source = None
        if o['role'] == 'CELL_SELL':
            parent = local.get(str(o['paired_order_id'])) if o.get('paired_order_id') else entry
            if not parent or parent.get('role') not in {'ENTRY', 'CELL_BUY'}:
                raise LedgerError('Exact source BUY unconfirmed')
            source = str(parent.get('exchange_order_id') or '')
        bindings.append(Binding(scope, str(o['exchange_order_id']), o['role'], source))
    history = client.execution_history_window(scope.symbol, start_ms=start, end_ms=end_ms)
    executions = [normalize_execution(scope, r) for r in history['list']]
    unique = {}
    for e in executions:
        if e.execution_id in unique and unique[e.execution_id] != e:
            raise LedgerError('Conflicting execution')
        unique[e.execution_id] = e
    for o in orders:
        if o.get('exchange_order_id') and str(o.get('status', '')).startswith('FILLED'):
            qty = sum((e.quantity for e in unique.values() if e.order_id == str(o['exchange_order_id'])), Decimal(0))
            if qty != number(o['quantity'], 'filled quantity'):
                row = _demo_order_fill(scope, client, o, start, end_ms) if qty == 0 else None
                if row is None:
                    raise LedgerError('Filled order history incomplete')
                e = normalize_execution(scope, row)
                unique[e.execution_id] = e
    ledger = rebuild(scope, unique.values(), bindings, history_complete=history.get('historyComplete'),
                     started_flat=True, one_way_confirmed=True)
    after = _position(client, scope.symbol)
    if _position_identity(before) != _position_identity(after):
        raise LedgerError('Position changed during acquisition')
    snapshot = ledger.report(mark_price=after['markPrice'], position_quantity=after['size'])
    if snapshot['status'] == 'MISMATCH':
        raise LedgerError('Inventory or fee conservation mismatch')
    result = {**snapshot, 'asOfMs': end_ms, 'markPrice': after['markPrice'],
              'cycleGeneration': cycle['cycle_generation'], 'fundingStatus': 'UNCONFIRMED',
              'totalStatus': 'UNCONFIRMED', 'totalCycleNetUsdt': None}
    # Pair accounting is independently useful even if transaction logs lag.
    try:
        transactions = client.transaction_log_window(start_ms=start, end_ms=end_ms)
        funding = _funding(scope, unique, transactions, start, end_ms)
        if set(ledger.paid_fees) - {'USDT'}:
            raise LedgerError('Historical fee conversion unavailable')
        with localcontext() as ctx:
            ctx.prec = 50
            result['totalCycleNetUsdt'] = (snapshot['virtualRealizedGrossUsdt']
                + snapshot['virtualUnrealizedGrossUsdt'] - ledger.paid_fees.get('USDT', Decimal(0)) + funding)
        result.update(fundingUsdt=funding, fundingStatus='API_SNAPSHOT_CONFIRMED', totalStatus='READY')
    except (BybitError, LedgerError, ValueError, KeyError, TypeError):
        pass
    return result


def _position(client, symbol):
    rows = client.position(symbol).get('list')
    if not isinstance(rows, list) or len(rows) != 1:
        raise LedgerError('Unique one-way position required')
    p = rows[0]
    if p.get('symbol') != symbol or str(p.get('positionIdx')) != '0' or p.get('side') != 'Buy':
        raise LedgerError('One-way LONG required')
    if number(p.get('size'), 'size') <= 0 or number(p.get('markPrice'), 'mark') <= 0:
        raise LedgerError('Active position required')
    integer(p.get('updatedTime'), 'position update')
    return p


def _position_identity(p):
    return tuple(p.get(k) for k in ('symbol', 'positionIdx', 'side', 'size', 'avgPrice', 'updatedTime'))


def _funding(scope, executions, history, start, end, *, liquidation_order_ids=()):
    if history.get('historyComplete') is not True:
        raise LedgerError('Transaction history incomplete')
    rows = {}
    for row in history['list']:
        if row.get('symbol') != scope.symbol:
            continue
        if not start <= integer(row.get('transactionTime'), 'transaction time') <= end:
            raise LedgerError('Transaction outside cycle')
        if row.get('currency') != 'USDT' or row.get('category') != 'linear':
            raise LedgerError('Unsupported transaction scope')
        key = str(row.get('id') or '')
        if not key or (key in rows and rows[key] != row):
            raise LedgerError('Conflicting transaction identity')
        rows[key] = row
    trade_types = {'TRADE', 'LIQUIDATION'} if liquidation_order_ids else {'TRADE'}
    trades = {str(r.get('tradeId')): r for r in rows.values() if r.get('type') in trade_types}
    if len(trades) != sum(r.get('type') in trade_types for r in rows.values()) or set(trades) != set(executions):
        raise LedgerError('Execution/transaction snapshot mismatch')
    funding = Decimal(0)
    for row in rows.values():
        if row.get('type') in trade_types:
            e = executions[str(row['tradeId'])]
            if (row.get('type') == 'LIQUIDATION') != (e.order_id in liquidation_order_ids):
                raise LedgerError('Liquidation transaction type mismatch')
            if e.order_id in liquidation_order_ids and (str(row.get('side')).upper() != e.side
                    or number(row.get('qty'), 'liquidation qty') != e.quantity
                    or number(row.get('tradePrice'), 'liquidation price') * e.quantity != e.quote_quantity):
                raise LedgerError('Liquidation transaction cash mismatch')
            if str(row.get('orderId')) != e.order_id or number(row.get('fee'), 'fee') != e.fee:
                raise LedgerError('Transaction trade mismatch')
        elif row.get('type') != 'SETTLEMENT':
            raise LedgerError('Unexpected symbol cash event')
        else:
            if number(row.get('cashFlow'), 'settlement cash') != 0 or number(row.get('fee'), 'settlement fee') != 0:
                raise LedgerError('Unsupported settlement')
        # Actual signed funding, never an assumed rate or closedPnl substitute.
        amount = row.get('funding')
        funding += number(amount, 'funding') if amount not in (None, '') else (
            Decimal(0) if row.get('type') in trade_types else number(amount, 'funding'))
    if liquidation_order_ids:
        # Independent native cash identity for the entire flat-to-flat cycle.
        cash = sum((e.quote_quantity if e.side == 'SELL' else -e.quote_quantity for e in executions.values()), Decimal(0))
        native_cash = sum((number(r.get('cashFlow'), 'cashFlow') for r in rows.values()), Decimal(0))
        native_change = sum((number(r.get('change'), 'change') for r in rows.values()), Decimal(0))
        fees = sum((e.fee for e in executions.values()), Decimal(0))
        if native_cash != cash or native_change != cash - fees + funding:
            raise LedgerError('Liquidation cycle cash conservation mismatch')
    return funding


def _demo_order_fill(scope, client, order, start_ms, end_ms):
    """Bybit DemoFilled market entries with no rows in /v5/execution/list.

    Demo run 78cc1d7a: 5 entries Filled (order history cumExecQty == qty) and 0 executions
    20 minutes later, so the budget-margin ledger blocked every grid. Demo only: the exact
    order's own exchange totals (cumExecQty, cumExecValue, cumExecFee) stand in as one
    execution. Any partial execution set, mismatch or missing field still blocks. Live: never.
    """
    store = vars(client).get('_coinhelm_fee_store')
    if not store or store[3] != 'DEMO' or not order.get('order_link_id'):
        return None
    rows = [r for r in client.order_history(scope.symbol, order_link_id=order['order_link_id']).get('list', [])
            if str(r.get('orderId')) == str(order['exchange_order_id']) and r.get('symbol') == scope.symbol]
    if len(rows) != 1:
        return None
    r = rows[0]
    try:
        qty, value, fee = (Decimal(str(r[k])) for k in ('cumExecQty', 'cumExecValue', 'cumExecFee'))
        at = int(r['updatedTime'])
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None
    if (r.get('orderStatus') != 'Filled' or qty != number(order['quantity'], 'filled quantity') or qty <= 0
            or value <= 0 or fee < 0 or not start_ms <= at <= end_ms or r.get('side') not in {'Buy', 'Sell'}):
        return None
    return {'symbol': scope.symbol, 'execType': 'Trade', 'side': r['side'], 'positionIdx': r.get('positionIdx', 0),
            'execId': 'ORDER-TOTAL:' + str(r['orderId']), 'orderId': str(r['orderId']), 'execQty': str(qty),
            'execValue': str(value), 'feeCurrency': 'USDT', 'execFee': str(fee), 'execTime': str(at)}
