from __future__ import annotations

import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .config import ConfigurationError
from .dashboard import ExchangeConnectionError
from .exchange.bybit import BybitMarketClient
from .exchange.binance_futures import BinanceMarketClient
from .exchange.interface import adapter_type
from .market import SYMBOL_PATTERN

MINUTE_MS = 60_000
DAY_MS = 86_400_000
PERIOD_MS = {"24h": DAY_MS, "7d": 7 * DAY_MS, "30d": 30 * DAY_MS}
PAGE_SIZE = 1000


def iso(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp / 1000, timezone.utc).isoformat()


def parse_candle(row: Any) -> dict:
    try:
        started = int(row[0])
        high, low = Decimal(str(row[2])), Decimal(str(row[3]))
        if started < 0 or not high.is_finite() or not low.is_finite() or low <= 0 or high < low:
            raise ValueError()
        return {"at": started, "high": high, "low": low}
    except (IndexError, TypeError, ValueError, InvalidOperation):
        raise ValueError("The exchange returned an incorrect candle; extremes are not calculated.") from None


def load_history(client, symbol: str, interval: str, start_ms: int, end_ms: int) -> list[dict]:
    candles = {}
    cursor = end_ms
    while cursor >= start_ms:
        response = client.klines(symbol, interval, PAGE_SIZE, end_ms=cursor)
        raw = response.get("list") or []
        if not raw:
            break
        page = [parse_candle(row) for row in raw]
        if any(row["at"] > cursor for row in page):
            raise ValueError("The exchange returned candles outside the requested range; the history is incomplete.")
        for candle in page:
            if candle["at"] >= start_ms:
                candles[candle["at"]] = candle
        oldest = min(row["at"] for row in page)
        if oldest > cursor:
            raise ValueError("Could not continue loading exchange history.")
        cursor = oldest - 1
    return sorted(candles.values(), key=lambda row: row["at"])


def extrema(candles: list[dict]) -> dict:
    if not candles:
        return {"high": None, "low": None, "highAt": None, "lowAt": None}
    high = max(candles, key=lambda row: row["high"])
    low = min(candles, key=lambda row: row["low"])
    return {"high": str(high["high"]), "low": str(low["low"]), "highAt": iso(high["at"]), "lowAt": iso(low["at"])}


def movements(candles: list[dict]) -> dict:
    result = {"fallPct": None, "risePct": None, "fallAt": None, "riseAt": None, "fallFromAt": None, "riseFromAt": None}
    if len(candles) < 2:
        return result
    peak, trough = candles[0], candles[0]
    fall, rise = Decimal("0"), Decimal("0")
    for candle in candles[1:]:
        drop = (candle["low"] / peak["high"] - 1) * 100
        increase = (candle["high"] / trough["low"] - 1) * 100
        if drop < fall:
            fall = drop
            result.update(fallAt=iso(candle["at"]), fallFromAt=iso(peak["at"]))
        if increase > rise:
            rise = increase
            result.update(riseAt=iso(candle["at"]), riseFromAt=iso(trough["at"]))
        # High and low within the same minute have no known execution order.
        if candle["high"] > peak["high"]:
            peak = candle
        if candle["low"] < trough["low"]:
            trough = candle
    result.update(fallPct=str(fall), risePct=str(rise))
    return result


class PriceChangesService:
    def __init__(self, profiles, config):
        self._profiles, self._config = profiles, config

    def calculate(self, user_id: str, symbol: str, period: str, *, now_ms: int | None = None) -> dict:
        symbol = symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(symbol) or not symbol.endswith("USDT"):
            raise ValueError("Select a USDT pair.")
        if period not in PERIOD_MS:
            raise ValueError("Choose 24 hours, 7 or 30 days.")
        account = self._profiles.exchange_connection(user_id)
        if not account:
            raise ExchangeConnectionError("Select a verified exchange account.")
        try:
            base_url = self._config.base_url_for(account["exchange"], account["trading_mode"])
        except ConfigurationError as exc:
            raise ExchangeConnectionError(str(exc)) from exc
        now = int(time.time() * 1000) if now_ms is None else now_ms
        start = now - PERIOD_MS[period]
        # Whole minute buckets inside the rolling requested window, plus the live bucket.
        first_minute = ((start + MINUTE_MS - 1) // MINUTE_MS) * MINUTE_MS
        with adapter_type(account["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(
            base_url=base_url, timeout_seconds=self._config.request_timeout_seconds,
        ) as client:
            selected = load_history(client, symbol, "1", first_minute, now)
            history = load_history(client, symbol, "D", 0, now)
            ticker = next((row for row in (client.ticker(symbol).get("list") or []) if row.get("symbol") == symbol), {})
        try:
            last = Decimal(str(ticker.get("lastPrice")))
            current = str(last) if last.is_finite() and last > 0 else None
        except InvalidOperation:
            current = None
        expected = (now // MINUTE_MS - first_minute // MINUTE_MS) + 1
        return {
            "symbol": symbol, "exchange": account["exchange"], "period": period,
            "currentPrice": current, "calculatedAt": iso(int(time.time() * 1000) if now_ms is None else now),
            "from": iso(start), "to": iso(now),
            "historical": {**extrema(history), "from": iso(history[0]["at"]) if history else None, "candles": len(history)},
            "selected": {**extrema(selected), **movements(selected), "candles": len(selected), "expectedCandles": expected, "complete": len(selected) == expected},
        }
