"""Complete flat-start Grid cash with separately proved native liquidation fills.

Read-only. No native execution is relabelled and no owned order is fabricated.
"""
from decimal import Decimal, localcontext
from .grid_cycle_economics import _executions, _trade_cash
from .grid_ledger import LedgerError, number
from .grid_liquidation import liquidation_candidates
from .exchange.grid_economics import grid_execution_fees, grid_cycle_funding, liquidation_executions

ZERO = Decimal(0)


def completed_liquidation_cash(scope, orders, trigger, client, *, start_ms, end_ms):
    with localcontext() as context:
        context.prec = 50
        expected = number(trigger.get('gridQuantityBeforeExternalClose'), 'volume before liquidation')
        if not expected or trigger.get('source') != 'EXCHANGE_NATIVE':
            raise LedgerError('The initial volume of liquidation has not been confirmed.')
        archived = trigger.get('liquidationOrders') or []
        ids = {str(r['orderId']) for r in archived}
        if not ids or len(ids) != len(archived):
            raise LedgerError('There are no unique liquidation order numbers.')
        history = client.liquidation_orders(scope.symbol, start_ms=start_ms)
        if history.get('historyComplete') is not True:
            raise LedgerError('The history of liquidation orders is incomplete.')
        native = liquidation_candidates([r for r in history['list'] if int(r['updatedTime']) <= end_ms], scope.symbol, start_ms, exchange=scope.exchange,
                                        closing_side='Sell' if expected > ZERO else 'Buy')
        if {str(r['orderId']) for r in native} != ids or len(native) != len(ids):
            raise LedgerError('Liquidation orders are at odds with the Grid archive.')
        normal = client.execution_history_window(scope.symbol, start_ms=start_ms, end_ms=end_ms)
        if scope.exchange == 'BYBIT':
            reader = getattr(client, 'liquidation_execution_history_window', None)
            if not callable(reader):
                raise LedgerError('The adapter did not confirm the history of liquidation executions.')
            external = reader(scope.symbol, start_ms=start_ms, end_ms=end_ms)
        else:
            external = {**normal, 'list': [r for r in normal['list'] if str(r.get('orderId')) in ids]}
        normal = {**normal, 'list': [r for r in normal['list'] if str(r.get('orderId')) not in ids]}
        fills, raw = _executions(scope, orders, normal, start_ms, end_ms)
        signed = lambda values: sum((e.quantity if e.side == 'BUY' else -e.quantity for e in values), ZERO)
        if signed(fills.values()) != expected:
            raise LedgerError('Executions do not account for the balance prior to liquidation.')
        forced = liquidation_executions(scope, external, ids)
        if set(forced) & set(fills) or not forced:
            raise LedgerError('Incomplete or repeated executions of liquidation.')
        for order in native:
            parts = [e for e in forced.values() if e.order_id == str(order['orderId'])]
            if (not parts or any(e.side != order['side'].upper() or not start_ms <= e.time_ms <= end_ms for e in parts)
                    or sum((e.quantity for e in parts), ZERO) != number(order['cumExecQty'], 'native qty')
                    or sum((e.quote_quantity for e in parts), ZERO) != number(order['cumExecValue'], 'native value')):
                raise LedgerError('Liquidation fills do not match the exchange order record.')
            if scope.exchange == 'BYBIT':
                paid = {}
                for e in parts: paid[e.fee_asset] = paid.get(e.fee_asset, ZERO) + e.fee
                if paid != {asset: number(fee, 'native fee') for asset, fee in (order.get('cumFeeDetail') or {}).items()}:
                    raise LedgerError('Liquidation fees do not match the exchange record.')
        fills.update(forced)
        if signed(fills.values()) != ZERO or sum((e.quantity for e in forced.values()), ZERO) != abs(expected):
            raise LedgerError('A full cycle with liquidation does not explain the zero balance.')
        fees, paid, marks = grid_execution_fees(scope, client, fills, raw + external['list'])
        gross = _trade_cash(fills)
        funding = grid_cycle_funding(scope, client, fills, start_ms=start_ms, end_ms=end_ms, liquidation_order_ids=ids)
        total = gross - fees + funding
        return dict(gross_pnl_usdt=gross if scope.exchange == 'BINANCE' else gross + funding,
                    fee_by_asset=paid, funding_usdt=funding, full_cycle_net_usdt=total,
                    net_pnl_market_usdt=gross-fees if scope.exchange == 'BINANCE' else None,
                    net_pnl_usdt=total if scope.exchange == 'BYBIT' else None,
                    market_pnl_status='READY' if scope.exchange == 'BINANCE' else None,
                    pnl_breakdown_status='READY' if scope.exchange == 'BYBIT' else None,
                    liquidation_cash_status='NATIVE_EXECUTIONS_CONFIRMED', fee_marks=marks)
