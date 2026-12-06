"""Shared exchange snapshot contract used by the existing strategy.

Adapters translate exchange parameters internally. The names in this contract
are historical CoinHelm names; they do not imply Bybit financial semantics.
"""
from typing import Any, Protocol


class ExchangeAdapter(Protocol):
    def account_info(self) -> dict[str, Any]: ...
    def wallet_balance(self) -> dict[str, Any]: ...
    def positions(self, symbol: str = '') -> dict[str, Any]: ...
    def open_orders(self, symbol: str = '') -> dict[str, Any]: ...
    def tickers_for_symbols(self, symbols) -> dict[str, Any]: ...
    def open_orders_for_symbols(self, symbols) -> dict[str, Any]: ...
    def order_history(self, symbol: str, **kwargs: Any) -> dict[str, Any]: ...
    def execution_history(self, symbol: str = '') -> dict[str, Any]: ...
    def execution_history_window(self, symbol: str, *, start_ms: int, end_ms: int) -> dict[str, Any]: ...
    def fee_rate(self, symbol: str) -> dict[str, Any]: ...
    def instrument_info(self, symbol: str) -> dict[str, Any]: ...
    def tickers(self, symbol: str = '') -> dict[str, Any]: ...
    def set_leverage(self, symbol: str, leverage: str) -> dict[str, Any]: ...
    def place_order(self, **kwargs: Any) -> dict[str, Any]: ...
    def place_grid_entry(self, **kwargs: Any) -> dict[str, Any]: ...
    def cancel_order(self, symbol: str, **kwargs: Any) -> dict[str, Any]: ...
    def amend_order(self, symbol: str, **kwargs: Any) -> dict[str, Any]: ...
    def add_margin(self, symbol: str, margin: str) -> dict[str, Any]: ...
    def set_trading_stop(self, symbol: str, **kwargs: Any) -> dict[str, Any]: ...
    def closed_pnl_for_symbol(self, symbol: str) -> dict[str, Any]: ...


def adapter_type(exchange: str, *, bybit: Any, binance: Any) -> Any:
    """Explicit provider selection; unknown providers never fall back to Bybit."""
    providers = {'BYBIT': bybit, 'BINANCE': binance}
    try:
        return providers[exchange.upper()]
    except KeyError as exc:
        raise ValueError('Unsupported exchange provider') from exc


def watch_connection(client, database, row):
    """Record signed read failures against the credential revision that was used."""
    from .fee_evidence import bind_fee_store
    bind_fee_store(client, database, row)
    if database is None or not {'id', 'user_id', 'api_key_ciphertext', 'api_secret_ciphertext'} <= row.keys():
        return client

    def rejected(status):
        with database.connect() as connection:
            connection.execute(
                """UPDATE exchange_connections SET verification_status=%s, updated_at=now()
                   WHERE id=%s AND user_id=%s AND exchange=%s AND trading_mode=%s
                     AND api_key_ciphertext=%s AND api_secret_ciphertext=%s
                     AND verified_at IS NOT DISTINCT FROM %s
                     AND verification_status IS DISTINCT FROM %s""",
                (status, row['id'], row['user_id'], row['exchange'], row['trading_mode'],
                 row['api_key_ciphertext'], row['api_secret_ciphertext'], row.get('verified_at'), status),
            )

    client._connection_rejected = rejected
    return client


def connection_rejected(client, status: str, reason: str) -> str:
    callback = getattr(client, '_connection_rejected', None)
    if callback:
        try:
            callback(status)
        except Exception:
            # Preserve the signed exchange failure if local status storage fails.
            import logging
            logging.getLogger(__name__).warning('Could not record exchange connection health')
    return f'Reconnection required. {reason}'
