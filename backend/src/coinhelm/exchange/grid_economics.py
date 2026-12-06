"""Native closing and funding evidence for the signed Grid ledger."""
from collections import defaultdict
from decimal import Decimal

from ..grid_fee_valuation import fee_valuation
from ..grid_ledger import LedgerError, number
from ..grid_working_economics import _funding
from .binance_futures import realized_closes

ZERO = Decimal(0)


def grid_execution_fees(scope, client, executions, raw):
    if scope.exchange == 'BINANCE':
        amount, proof = fee_valuation(raw, client)
        return amount, proof['paid'], proof['marks']
    if any(fill.fee_asset != 'USDT' for fill in executions.values()):
        raise LedgerError('Bybit: fee currency requires reconciliation.')
    amount = sum((fill.fee for fill in executions.values()), ZERO)
    return amount, {'USDT': amount}, {}


def neutral_closed_net(scope, client, executions, raw, signed_size, marks, *, start_ms, end_ms):
    if scope.exchange == 'BINANCE':
        closes = realized_closes(raw, signed_size)
        bnb_mark = marks.get('BNB', {}).get('price')
        net = ZERO
        for row in closes:
            fees = row['feeByAsset']
            if set(fees) - {'USDT', 'BNB'} or ('BNB' in fees and not bnb_mark):
                raise LedgerError('Binance: no confirmed closing fee estimate.')
            fee = number(fees.get('USDT', '0'), 'USDT fee')
            if 'BNB' in fees:
                fee += number(fees['BNB'], 'BNB fee') * number(bnb_mark, 'BNB Mark')
            net += number(row['grossPnlUsdt'], 'realized PnL') - fee
        return net

    expected = defaultdict(lambda: ZERO)
    sides = {}
    for row in raw:
        fill = executions[str(row['execId'])]
        closed = number(row.get('closedSize'), 'closedSize')
        if not ZERO <= closed <= fill.quantity:
            raise LedgerError('Bybit: closed size requires reconciliation.')
        if closed:
            expected[fill.order_id] += closed
            sides[fill.order_id] = fill.side
    if not expected:
        return ZERO
    history = client.closed_pnl_range(since_ms=start_ms, until_ms=end_ms, symbol=scope.symbol)
    matches = {}
    for row in history['list']:
        order_id = str(row['orderId'])
        if (row.get('symbol') != scope.symbol or order_id not in expected or order_id in matches
                or str(row.get('side')).upper() != sides[order_id]
                or number(row.get('closedSize'), 'closed order size') != expected[order_id]):
            raise LedgerError('Bybit: closing history differs from executions.')
        # Native closedPnl includes allocated opening/closing fees and funding.
        number(row.get('openFee'), 'openFee')
        number(row.get('closeFee'), 'closeFee')
        matches[order_id] = number(row.get('closedPnl'), 'closedPnl')
    if matches.keys() != expected.keys():
        raise LedgerError('Bybit: closing history has not yet confirmed all orders.')
    return sum(matches.values(), ZERO)


def grid_cycle_funding(scope, client, executions, *, start_ms, end_ms, liquidation_order_ids=()):
    if scope.exchange == 'BINANCE':
        return client.funding_history_window(scope.symbol, start_ms=start_ms, end_ms=end_ms)
    transactions = client.transaction_log_window(start_ms=start_ms, end_ms=end_ms)
    return _funding(scope, executions, transactions, start_ms, end_ms, liquidation_order_ids=liquidation_order_ids)


def liquidation_executions(scope, history, order_ids):
    """Normalize explicitly classified native forced fills, never relabel BustTrade as Trade."""
    from ..grid_ledger import Execution, identifier, integer, normalize_execution
    if history.get('historyComplete') is not True:
        raise LedgerError('Liquidation execution history is incomplete.')
    fills = {}
    for row in history['list']:
        if str(row.get('orderId')) not in order_ids:
            raise LedgerError('The liquidation execution belongs to another order.')
        if scope.exchange == 'BINANCE':
            fill = normalize_execution(scope, row)
        else:
            if (row.get('execType') != 'BustTrade' or row.get('symbol') != scope.symbol
                    or row.get('side') not in {'Buy', 'Sell'}
                    or str(row.get('positionIdx', '0')) != '0'
                    or row.get('extraFees') not in (None, '', '0')):
                raise LedgerError('Unconfirmed Bybit liquidation execution type.')
            fill = Execution(scope, identifier(row.get('execId'), 'execId'),
                identifier(row.get('orderId'), 'orderId'), row['side'].upper(),
                number(row.get('execQty'), 'execQty'), number(row.get('execValue'), 'execValue'),
                identifier(row.get('feeCurrency'), 'feeCurrency'), number(row.get('execFee'), 'execFee'),
                integer(row.get('execTime'), 'execTime'))
            if number(row.get('closedSize'), 'closedSize') != fill.quantity:
                raise LedgerError('The liquidation execution does not confirm the full closed size.')
        if fill.execution_id in fills:
            raise LedgerError('Duplicate liquidation execution.')
        fills[fill.execution_id] = fill
    return fills
