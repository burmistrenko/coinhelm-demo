from __future__ import annotations

import re
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from .exchange.interface import ExchangeAdapter, adapter_type
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient
from .config import ConfigurationError, ExchangeRuntimeConfig
from .dashboard import ExchangeConnectionError
from .exchange.bybit import BybitMarketClient
from .repositories import ProfileRepository


SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{3,30}$")
BYBIT_INTERVALS = frozenset({"1", "3", "5", "15", "30", "60", "120", "240", "360", "720", "D", "W", "M"})


def map_klines(result: dict[str, Any]) -> list[dict[str, str]]:
    rows = result.get("list") or []
    candles = []
    for row in reversed(rows):
        if not isinstance(row, list) or len(row) < 7:
            continue
        candles.append({
            "startedAt": str(row[0]),
            "open": str(row[1]),
            "high": str(row[2]),
            "low": str(row[3]),
            "close": str(row[4]),
            "volume": str(row[5]),
            "turnover": str(row[6]),
        })
    return candles


class MarketService:
    def __init__(self, profiles: ProfileRepository, config: ExchangeRuntimeConfig) -> None:
        self._profiles = profiles
        self._config = config

    def quote(self, user_id: str, symbol: str) -> dict[str, Any]:
        normalized=symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(normalized):
            raise ValueError('Incorrect ticker.')
        row=self._profiles.exchange_connection(user_id)
        if not row:raise ExchangeConnectionError('Select an exchange account.')
        try:base_url=self._config.base_url_for(row['exchange'],row['trading_mode'])
        except ConfigurationError as exc:raise ExchangeConnectionError(str(exc)) from exc
        from .ui_reads import public_snapshot
        from .exchange.bybit import BybitError
        def load():
            with adapter_type(row['exchange'],bybit=BybitMarketClient,binance=BinanceMarketClient)(
                base_url=base_url,timeout_seconds=self._config.request_timeout_seconds) as client:
                rows=client.ticker(normalized).get('list')
            if not isinstance(rows,list):raise BybitError('The exchange has not confirmed the list of quotes.')
            exact=[item for item in rows if isinstance(item,dict) and item.get('symbol')==normalized]
            if len(exact)!=1:raise BybitError('The exchange has not confirmed the quotation of the selected coin.')
            item=exact[0]
            try:
                values={key:Decimal(str(item[key])) for key in ('lastPrice','bid1Price','ask1Price')}
                if any(not value.is_finite() or value<=0 for value in values.values()) or values['bid1Price']>=values['ask1Price']:
                    raise ValueError()
            except (KeyError,InvalidOperation,ValueError,TypeError):
                raise BybitError('The exchange has not confirmed the current price and the best BUY/SELL prices.') from None
            return {'symbol':normalized,'exchange':row['exchange'],'tradingMode':row['trading_mode'],
                **{key:format(value,'f') for key,value in values.items()},'observedAt':int(time.time()*1000)}
        return public_snapshot(('entry-quote',row['exchange'],row['trading_mode'],base_url,normalized),load)

    def candles(self, user_id: str, symbol: str, interval: str, limit: int) -> dict[str, Any]:
        normalized = symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(normalized):
            raise ValueError("Symbol must contain only uppercase letters and digits")
        if interval not in BYBIT_INTERVALS:
            raise ValueError("Unsupported Bybit candle interval")
        row = self._profiles.exchange_connection(user_id)
        if not row:
            raise ExchangeConnectionError("Configure an exchange connection first")
        try:
            base_url = self._config.base_url_for(row["exchange"], row["trading_mode"])
        except ConfigurationError as exc:
            raise ExchangeConnectionError(str(exc)) from exc
        from .ui_reads import public_snapshot
        def load():
            with adapter_type(row["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(
                base_url=base_url, timeout_seconds=self._config.request_timeout_seconds,
            ) as client:
                result = client.klines(normalized, interval, limit)
            import time
            return {"exchange":row["exchange"],"tradingMode":row["trading_mode"],
                    "symbol":normalized,"interval":interval,"candles":map_klines(result),
                    "observedAt":int(time.time()*1000)}
        return public_snapshot((row['exchange'],row['trading_mode'],base_url,normalized,interval,limit),load)
