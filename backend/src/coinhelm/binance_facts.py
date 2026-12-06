"""Account-scoped Binance checks and durable exact execution facts."""
import json
from datetime import datetime, timezone
from typing import Any

from .exchange.binance_futures import BinanceFuturesClient, BinanceFuturesError


class BinanceFactsRepository:
    def __init__(self, database):
        self.database = database

    def save_executions(self, account_id: str, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        with self.database.connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany('''
                    INSERT INTO binance_executions
                      (exchange_connection_id,symbol,trade_id,order_id,commission,commission_asset,
                       realized_pnl,quantity,price,quote_quantity,is_maker,side,position_side,execution_time_ms)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (exchange_connection_id,symbol,trade_id) DO UPDATE SET
                      commission=EXCLUDED.commission,commission_asset=EXCLUDED.commission_asset,
                      realized_pnl=EXCLUDED.realized_pnl,quantity=EXCLUDED.quantity,
                      price=EXCLUDED.price,quote_quantity=EXCLUDED.quote_quantity,
                      is_maker=EXCLUDED.is_maker,side=EXCLUDED.side,
                      position_side=EXCLUDED.position_side,execution_time_ms=EXCLUDED.execution_time_ms
                ''', [(account_id,r['symbol'],r['id'],r['orderId'],r['commission'],r['commissionAsset'],
                       r['realizedPnl'],r['qty'],r['price'],r['quoteQty'],r['maker'],r['side'],
                       r.get('positionSide','BOTH'),r['time']) for r in rows])

    def sink(self, account_id: str):
        return lambda rows: self.save_executions(account_id, rows)

    def save_preflight(self, account_id: str, facts: dict[str, Any]) -> None:
        with self.database.connect() as connection:
            connection.execute('''INSERT INTO binance_account_preflight (exchange_connection_id,facts)
                VALUES (%s,%s::jsonb) ON CONFLICT (exchange_connection_id) DO UPDATE
                SET facts=EXCLUDED.facts,checked_at=now()''', (account_id,json.dumps(facts)))

    def preflight(self, account_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute('SELECT facts,checked_at FROM binance_account_preflight WHERE exchange_connection_id=%s', (account_id,)).fetchone()
        return {**row['facts'], 'checkedAt': row['facts'].get('checkedAt') or row['checked_at'].isoformat()} if row else None


def check_binance_account(config, security, database, account, *, enable_discount: bool = True,
                         symbol: str = 'BTCUSDT', probe_stream: bool = True) -> dict[str, Any]:
    """No order, leverage, margin, transfer, or position change during preflight."""
    from .exchange.binance_stream import BinancePrivateStream
    repo = BinanceFactsRepository(database)
    facts: dict[str, Any] = {'exchange':'BINANCE', 'symbol':symbol, 'api':'UNCONFIRMED',
                            'warnings':[], 'checkedAt':datetime.now(timezone.utc).isoformat(),
                            'tradingMode':account['trading_mode'], 'verifiedAt':str(account.get('verified_at'))}
    try:
        key = security.decrypt(account['api_key_ciphertext'])
        secret = security.decrypt(account['api_secret_ciphertext'])
        with BinanceFuturesClient(base_url=config.base_url_for('BINANCE',account['trading_mode']),
                api_key=key,api_secret=secret,recv_window_ms=config.recv_window_ms,
                timeout_seconds=config.request_timeout_seconds,
                execution_sink=repo.sink(str(account['id']))) as client:
            mode = client.account_info()
            facts.update(api='OK', mode='Single Asset · One-way', futuresPermission=mode['canTrade'])
            if account['trading_mode']=='LIVE':
                from .exchange.binance import BinanceConnectionClient, validate_binance_connection, BinanceError
                try:
                    with BinanceConnectionClient(base_url=config.binance_base_url_for('LIVE'),
                            wallet_base_url=config.binance_wallet_base_url,api_key=key,api_secret=secret,
                            recv_window_ms=config.recv_window_ms,timeout_seconds=config.request_timeout_seconds) as permissions_client:
                        permissions=permissions_client.key_permissions()
                    validate_binance_connection({'assets':[{'asset':'USDT'}]},mode,permissions)
                    facts['keyPermissions']='OK'
                except (BinanceError,ValueError):
                    facts['keyPermissions']='UNCONFIRMED'
                    facts['warnings'].append('Key rights are not confirmed: Reading and Futures are needed, without Withdraw/Spot/Margin/Transfer.')
            wallet = client.wallet_balance()['list'][0]['coin'][0]
            facts.update(usdtBalance=wallet['walletBalance'],usdtAvailableBalance=wallet['availableBalance'])
            facts['marginMode'] = client.symbol_margin_mode(symbol)
            if facts['marginMode'] != 'ISOLATED_MARGIN':
                facts['warnings'].append(f'{symbol}: select Isolated on Binance before trading. The check does not change the margin mode.')
            discount = client.fee_discount_status(enable=enable_discount)
            facts['fees'] = client.fee_details(symbol,discount)
            facts['warnings'].extend(discount['warnings'])
            executions = client.execution_history(symbol)['list']
            bnb_fills = [r for r in executions if r['commissionAsset']=='BNB']
            facts['bnbCommissionObserved'] = bool(bnb_fills)
            facts['executionFeeAssets'] = sorted({r['commissionAsset'] for r in executions})
            # A BNB charge confirms payment currency, not an exact USDT exchange
            # value or discount percentage. Keep those evidence levels distinct.
            if bnb_fills:
                facts['warnings'].append('There are actual fees in BNB. Their exact valuation in USDT and the size of the applied discount require separate confirmation.')
            if probe_stream:
                stream = BinancePrivateStream(websocket_url=config.private_ws_url_for('BINANCE',account['trading_mode']),
                    rest_base_url=config.base_url_for('BINANCE',account['trading_mode']), api_key=key,api_secret=secret,
                    auth_window_ms=config.recv_window_ms,open_timeout_seconds=config.request_timeout_seconds)
                try:
                    stream.probe()
                    facts['privateStream'] = 'OK'
                except Exception:
                    facts['privateStream'] = 'UNAVAILABLE'
                    facts['warnings'].append('Private stream is not available; reconciliation continues via REST.')
            else:
                facts['privateStream'] = 'NOT_CHECKED'
    except (BinanceFuturesError, ValueError, KeyError, TypeError):
        facts['error'] = 'Binance verification has not been completed. Check Futures permissions, account mode and API access.'
    repo.save_preflight(str(account['id']),facts)
    return facts
