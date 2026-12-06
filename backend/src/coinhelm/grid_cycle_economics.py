"""Shared read-only Mark reconciliation for Grid cycles that start flat."""
from collections import defaultdict
from decimal import Decimal, localcontext

from .exchange.bybit import BybitError
from .exchange.grid_economics import neutral_closed_net, grid_execution_fees, grid_cycle_funding
from .grid_ledger import LedgerError, integer, normalize_execution, number
from .grid_neutral import native_position
from .multi_grid import estimate_grid_market_close

ZERO = Decimal(0)
READ_ERRORS = (BybitError, ValueError, ArithmeticError, KeyError, TypeError)


def _executions(scope, orders, history, start, end):
    if history.get('historyComplete') is not True:
        raise LedgerError('The execution history has not been fully loaded.')
    if any(not order['exchange_order_id'] and (order['status'] in {'SENT', 'UNCERTAIN'}
            or number(order.get('executed_quantity') or ZERO, 'journal quantity') > ZERO) for order in orders):
        raise LedgerError('We are waiting for confirmation of the exchange order number.')
    owned = {str(order['exchange_order_id']): order for order in orders if order['exchange_order_id']}
    if len(owned) != sum(bool(order['exchange_order_id']) for order in orders):
        raise LedgerError('Duplicate order ID in the grid activity log.')
    fills, raw = {}, []
    quantities = defaultdict(lambda: ZERO)
    for row in history['list']:
        fill = normalize_execution(scope, row)
        order = owned.get(fill.order_id)
        if not order or order['side'].upper() != fill.side or not start <= fill.time_ms <= end:
            raise LedgerError('The execution does not match the order of this grid.')
        if fill.execution_id in fills:
            raise LedgerError('Duplicate fill in history.')
        limit = order.get('quantity')
        if limit is not None and quantities[fill.order_id] + fill.quantity > number(limit, 'order quantity'):
            raise LedgerError('The executed volume exceeds the grid order volume.')
        fills[fill.execution_id] = fill
        raw.append(row)
        quantities[fill.order_id] += fill.quantity
    for key, order in owned.items():
        exact = order.get('executed_quantity')
        if (exact is not None and quantities[key] != number(exact, 'journal quantity')
                or order.get('has_fill') and quantities[key] <= ZERO):
            raise LedgerError('We expect the execution history to coincide with the grid log.')
    return fills, raw


def _position_key(position, signed_size):
    return (signed_size, position.get('avgPrice'), position.get('updatedTime'),
            position.get('updateTime'), position.get('seq'))


def ordinary_cycle_economics(scope, cycle, client):
    orders = cycle['orders']
    entries = [order for order in orders if order['role'] == 'ENTRY']
    if len(entries) != 1 or not cycle.get('cycle_generation'):
        raise LedgerError('The initial entry of the cycle is not confirmed.')
    entry = entries[0]
    if not entry.get('exchange_order_id') or not entry['status'].startswith('FILLED'):
        raise LedgerError('The execution of the original entry was not confirmed.')
    exact = [row for row in client.order_history(scope.symbol, order_link_id=entry['order_link_id'])['list']
             if str(row.get('orderId')) == str(entry['exchange_order_id'])
             and row.get('symbol') == scope.symbol and row.get('side') == 'Buy']
    if len(exact) != 1:
        raise LedgerError('The exchange has not confirmed the time of the original entry.')
    start = integer(exact[0]['createdTime'], 'ENTRY time')
    owned = [
        {**order, 'executed_quantity': order.get('executed_quantity') if order.get('executed_quantity') is not None
         else order['quantity'] if order['status'].startswith('FILLED') else None,
         'has_fill': order['status'].startswith('FILLED')}
        for order in orders
    ]
    ids = {str(order['exchange_order_id']) for order in orders if order.get('exchange_order_id')}
    owned.extend({'exchange_order_id': identity, 'side': 'Sell', 'status': 'OBSERVED', 'has_fill': True}
                 for identity in cycle.get('lifebuoy_closed_order_ids', []) if identity not in ids)
    return reconcile_cycle_economics(scope, owned, client, start, long_only=True)


def reconcile_cycle_economics(scope, orders, client, start, *, include_closed=False, long_only=False,
                              close_taker_rate=None):
    with localcontext() as context:
        context.prec = 50
        return _reconcile(scope, orders, client, start, include_closed, long_only, close_taker_rate)


def _reconcile(scope, orders, client, start, include_closed, long_only, close_taker_rate):
    before, signed_size = native_position(client, scope.symbol)
    if long_only and signed_size < ZERO:
        raise LedgerError('The exchange did not confirm the LONG position of this cycle.')
    end = client._clock_ms()
    if start > end or integer(before.get('updatedTime') or before.get('updateTime') or '0', 'position update') > end:
        raise LedgerError('The position is newer than the history slice.')
    history = client.execution_history_window(scope.symbol, start_ms=start, end_ms=end)
    fills, raw = _executions(scope, orders, history, start, end)
    signed_fills = sum((e.quantity if e.side == 'BUY' else -e.quantity for e in fills.values()), ZERO)
    if signed_fills != signed_size:
        raise LedgerError('The executed volume diverges from the exchange position.')

    result = {'asOfMs': end, 'closedNetUsdt': None, 'totalNetUsdt': None,
              'fundingUsdt': None, 'feesUsdt': None, 'feeByAsset': {}, 'feeMarks': {}}
    try:
        funding = grid_cycle_funding(scope, client, fills, start_ms=start, end_ms=end)
        result['fundingUsdt'] = funding
    except READ_ERRORS:
        result['fundingMessage'] = 'Funding requires reconciliation with the exchange.'

    try:
        fee, paid, marks = grid_execution_fees(scope, client, fills, raw)
    except READ_ERRORS:
        fee, marks = None, {}
        result['feeMessage'] = 'Actual fees require verification.'
    else:
        result.update(feesUsdt=fee, feeByAsset=paid, feeMarks=marks)

    if include_closed:
        try:
            result['closedNetUsdt'] = neutral_closed_net(
                scope, client, fills, raw, signed_size, marks, start_ms=start, end_ms=end)
        except READ_ERRORS:
            result['closedMessage'] = 'The exchange has not yet confirmed all closures or their fees.'

    if close_taker_rate is not None:
        quote = _market_close(scope, client, before, signed_size, fills, result, close_taker_rate)

    after, after_size = native_position(client, scope.symbol)
    if _position_key(before, signed_size) != _position_key(after, after_size):
        raise LedgerError('The position changed during reconciliation.')
    if close_taker_rate is not None:
        return quote
    mark = number(after.get('markPrice'), 'Mark Price')
    if mark <= ZERO:
        raise LedgerError('The exchange has not confirmed the Mark Price.')
    result['markPrice'] = mark
    if fee is not None and result['fundingUsdt'] is not None:
        # Signed cash identity from a verified flat start. Realized/allocated
        # close NET is a separate metric and must never be added again.
        result['totalNetUsdt'] = _trade_cash(fills) + signed_size * mark - fee + result['fundingUsdt']
    return result


def _trade_cash(fills):
    return sum((fill.quote_quantity if fill.side == 'SELL' else -fill.quote_quantity
                for fill in fills.values()), ZERO)


def completed_flat_cycle_cash(scope, orders, client, *, start_ms, end_ms):
    """Reconcile a closed flat-start cycle against its immutable history window."""
    with localcontext() as context:
        context.prec = 50
        history = client.execution_history_window(scope.symbol, start_ms=start_ms, end_ms=end_ms)
        fills, raw = _executions(scope, orders, history, start_ms, end_ms)
        if sum((fill.quantity if fill.side == 'BUY' else -fill.quantity
                for fill in fills.values()), ZERO) != ZERO:
            raise LedgerError('The executions of the completed grid do not explain the zero remainder.')
        fees, paid, marks = grid_execution_fees(scope, client, fills, raw)
        gross = _trade_cash(fills)
        trading_net = gross - fees
        try:
            funding = grid_cycle_funding(scope, client, fills, start_ms=start_ms, end_ms=end_ms)
        except READ_ERRORS:
            funding = None
        total = trading_net + funding if funding is not None else None
        return {
            'gross_pnl_usdt': gross if scope.exchange == 'BINANCE' else gross + funding if funding is not None else None,
            'fee_by_asset': paid,
            'fee_marks': marks,
            'funding_usdt': funding,
            'full_cycle_net_usdt': total,
            'net_pnl_market_usdt': trading_net if scope.exchange == 'BINANCE' else None,
            'net_pnl_usdt': total if scope.exchange == 'BYBIT' else None,
            'market_pnl_status': 'READY' if scope.exchange == 'BINANCE' else None,
            'pnl_breakdown_status': ('READY' if total is not None else 'INCOMPLETE') if scope.exchange == 'BYBIT' else None,
        }


def _market_close(scope, client, position, signed_size, fills, evidence, taker):
    fees, funding = evidence['feesUsdt'], evidence['fundingUsdt']
    if fees is None or funding is None:
        raise LedgerError(evidence.get('feeMessage') or evidence.get('fundingMessage'))

    average = number(position.get('avgPrice'), 'average position price') if signed_size else ZERO
    if signed_size and average <= ZERO:
        raise LedgerError('The exchange has not confirmed the average price of the position.')
    # Remove the remaining inventory at its native cost basis before valuing
    # the prospective exit. Fees and funding enter the cycle cash exactly once.
    realized_gross = _trade_cash(fills) + signed_size * average
    grid_profit = realized_gross - fees + funding
    book = client.orderbook(scope.symbol, limit=50) if signed_size else {}
    depth = {'asks': book.get('a') or []} if signed_size < ZERO else {'bids': book.get('b') or []}
    try:
        estimate = estimate_grid_market_close(
            quantity=abs(signed_size), average_price=average, grid_profit=grid_profit,
            taker_fee_rate=taker, **depth,
        )
    except ValueError as exc:
        raise LedgerError(str(exc)) from exc
    return {
        **estimate, 'exitVwap': estimate['exitVwap'] if signed_size else None,
        'averagePrice': average, 'signedQuantity': signed_size, 'takerFeeRate': taker,
        'bestBid': book.get('b', [[None]])[0][0], 'bestAsk': book.get('a', [[None]])[0][0],
        'symbol': scope.symbol, 'action': 'CLOSE',
        'observedAtMs': int(book.get('ts') or client._clock_ms()),
        'gridProfitUsdt': grid_profit, 'realizedGrossUsdt': realized_gross,
        'paidFeesUsdt': fees, 'fundingUsdt': funding,
        'feeValuation': {'marks': evidence['feeMarks']},
    }
