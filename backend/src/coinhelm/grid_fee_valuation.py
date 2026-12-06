"""Value actual Binance fees at a fresh BNB Mark, never as historical USDT cash."""
from decimal import Decimal

from .grid_budget_margin import number


def fee_valuation(executions, client=None):
    paid = {}
    for fill in executions:
        fee = number(fill['commission'])
        if not fee:
            continue
        asset = fill.get('commissionAsset')
        if asset not in {'USDT', 'BNB'}:
            raise ValueError(f'fee currency {asset} is not supported; Margin allocation and protective closing require verification.')
        paid[asset] = paid.get(asset, Decimal(0)) + fee
    marks = {}
    if paid.get('BNB'):
        if client is None or not callable(getattr(client, 'mark_price', None)):
            raise ValueError('There is no confirmed BNB/USDT price to estimate the fee.')
        ticker = client.mark_price('BNBUSDT')
        if not isinstance(ticker, dict) or ticker.get('symbol') != 'BNBUSDT':
            raise ValueError('The exact price of BNB/USDT for estimating the fee has not been confirmed.')
        try:
            price = number(ticker.get('price'))
        except (ValueError, ArithmeticError, TypeError) as exc:
            raise ValueError('There is no confirmed BNB/USDT price to estimate the fee.') from exc
        if price <= 0:
            raise ValueError('There is no positive BNB/USDT price to evaluate the fee.')
        marks['BNB'] = {'price': str(price), 'time': str(ticker.get('time') or '')}
    total = paid.get('USDT', Decimal(0)) + paid.get('BNB', Decimal(0)) * Decimal(marks.get('BNB', {}).get('price', '0'))
    return total, {'method': 'ACTUAL_ASSET_AT_CURRENT_MARK',
                   'paid': {asset: str(fee) for asset, fee in paid.items()}, 'marks': marks}
