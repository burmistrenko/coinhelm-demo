"""Native cash facts for a read-only full-cycle close estimate."""
from decimal import Decimal
from ..grid_ledger import number, integer
from ..grid_fee_valuation import fee_valuation
from ..grid_working_economics import _funding

ZERO = Decimal(0)


def cycle_cash(client, scope, raw, unique, position, start, end):
    if scope.exchange == 'BINANCE':
        if client.symbol_margin_mode(scope.symbol) != 'ISOLATED_MARGIN':
            raise ValueError('Cycle funding is confirmed only for an isolated Binance position.')
        history = client.position_margin_history_window(scope.symbol, start_ms=start, end_ms=end)
        if history.get('historyComplete') is not True or not isinstance(history.get('list'), list):
            raise ValueError('Incomplete Binance funding history.')
        funding = wallet = ZERO
        for row in history['list']:
            if (row.get('symbol') != scope.symbol or row.get('asset') != 'USDT'
                    or row.get('positionSide') != 'BOTH'
                    or not start <= integer(row.get('time'), 'margin time') <= end
                    or row.get('deltaType') not in {'USER_ADJUST', 'TRADE', 'FUNDING_FEE'}):
                raise ValueError('Binance cash events are not confirmed.')
            amount = number(row.get('amount'), 'margin amount')
            wallet += amount
            if row['deltaType'] == 'FUNDING_FEE':
                funding += amount
        if wallet != number(position.get('isolatedWallet'), 'isolated wallet'):
            raise ValueError('Cash event history does not yet reconcile with the Binance wallet.')
        fees, valuation = fee_valuation(raw, client)
        gross = sum((number(r.get('realizedPnl'), 'realized PnL') for r in raw), ZERO)
        return dict(gross=gross, fees=fees, funding=funding, valuation=valuation)
    if scope.exchange == 'BYBIT':
        history = client.transaction_log_window(start_ms=start, end_ms=end)
        funding = _funding(scope, unique, history, start, end)
        gross = fees = ZERO
        seen = set()
        for row in history['list']:
            if row.get('symbol') != scope.symbol:
                continue
            if row['id'] in seen:
                raise ValueError('Duplicate Bybit cash-flow event.')
            seen.add(row['id'])
            cash = number(row.get('cashFlow'), 'cashFlow')
            fee = number(row.get('fee'), 'fee')
            f = number(row.get('funding') or '0', 'funding')
            if number(row.get('change'), 'change') != cash + f - fee:
                raise ValueError('Bybit cash events do not reconcile.')
            gross += cash
            fees += fee
        if any(e.fee_asset != 'USDT' for e in unique.values()):
            raise ValueError('Bybit fee conversion to USDT is not confirmed.')
        if fees != sum((e.fee for e in unique.values()), ZERO):
            raise ValueError('Bybit fees do not match the executions.')
        return dict(gross=gross, fees=fees, funding=funding,
                    valuation={'method': 'NATIVE_USDT', 'paid': {'USDT': str(fees)}, 'marks': {}})
    raise ValueError('The exchange does not support a confirmed closing calculation.')
