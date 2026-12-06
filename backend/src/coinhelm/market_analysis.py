from __future__ import annotations

from decimal import Decimal, InvalidOperation
import time

from .volatility_universe import filter_universe
from .movement_analysis import movement_metrics
from typing import Any
from urllib.parse import urlparse

import httpx

from .exchange.interface import ExchangeAdapter, adapter_type
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient
from .config import ConfigurationError, ExchangeRuntimeConfig
from .dashboard import ExchangeConnectionError
from .exchange.bybit import BybitMarketClient
from .repositories import MarketAnalysisRepository, ProfileRepository
from .security import SecurityService


class OpenAIAnalysisError(RuntimeError):
    pass


def _placeholder_openai_url(value: Any) -> bool:
    hostname = (urlparse(str(value or "").strip()).hostname or "").lower().rstrip(".")
    reserved = ("example.com", "example.net", "example.org", "example.test")
    return any(hostname == suffix or hostname.endswith(f".{suffix}") for suffix in reserved)


def _connection_issue(row: dict[str, Any] | None, key: str = "") -> str | None:
    if not row:
        return "First, set up your OpenAI connection."
    if not key:
        return "OpenAI API key is empty."
    if _placeholder_openai_url(row.get("base_url")):
        return (
            "The OpenAI connection uses a test Base URL. Enter the production endpoint and save the connection again."
        )
    verification_status = str(row.get("verification_status") or "").strip().lower()
    if verification_status and verification_status not in {"ok", "verified"}:
        return (
            "OpenAI connection has not been verified. Check the address, API key and model in connections."
        )
    return None


def _number(value: Any) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")
    return parsed if parsed.is_finite() else Decimal("0")


def _output_text(body: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    text_parts: list[str] = []
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for content in item.get("content") or []:
                if not isinstance(content, dict) or content.get("type") != "output_text":
                    continue
                text_parts.append(str(content.get("text") or ""))
                for annotation in content.get("annotations") or []:
                    if not isinstance(annotation, dict) or annotation.get("type") != "url_citation":
                        continue
                    citation = annotation.get("url_citation") or annotation
                    url = str(citation.get("url") or "")
                    if url and url not in seen:
                        seen.add(url)
                        sources.append({"url": url, "title": str(citation.get("title") or url)})
        if item.get("type") == "web_search_call":
            action = item.get("action") or {}
            for source in action.get("sources") or []:
                if not isinstance(source, dict):
                    continue
                url = str(source.get("url") or "")
                if url and url not in seen:
                    seen.add(url)
                    sources.append({"url": url, "title": str(source.get("title") or url)})
    text = "\n\n".join(part.strip() for part in text_parts if part.strip())
    if not text:
        raise OpenAIAnalysisError("OpenAI did not return analysis text.")
    return text, sources


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]), "kind": row["kind"], "title": row["title"],
        "period": row["period"], "exchange": row["exchange"],
        "symbols": list(row["symbols"] or []), "content": row["content"],
        "sources": row["sources"] or [], "modelId": row["model_id"],
        "facts": row.get("facts") or [], "prompt": row.get("prompt"),
        "aiError": row.get("ai_error"), "metadata": row.get("metadata") or {},
        "createdAt": row["created_at"].isoformat(),
    }


class MarketAnalysisService:
    def __init__(
        self, profiles: ProfileRepository, analyses: MarketAnalysisRepository,
        security: SecurityService, exchange_config: ExchangeRuntimeConfig,
    ) -> None:
        self._profiles = profiles
        self._analyses = analyses
        self._security = security
        self._exchange_config = exchange_config

    def _exchange(self, user_id: str) -> tuple[dict[str, Any], str]:
        row = self._profiles.exchange_connection(user_id)
        if not row:
            raise ExchangeConnectionError("First, set up a connection to the exchange.")
        try:
            return row, self._exchange_config.base_url_for(row["exchange"], row["trading_mode"])
        except ConfigurationError as exc:
            raise ExchangeConnectionError(str(exc)) from exc

    def availability(self, user_id: str) -> dict[str, Any]:
        row = self._profiles.openai_connection(user_id)
        key = self._security.decrypt(row["api_key_ciphertext"]) if row else ""
        issue = _connection_issue(row, key)
        return {
            "available": issue is None,
            "reason": issue,
            "verificationStatus": row.get("verification_status") if row else None,
            "verifiedAt": row["verified_at"].isoformat() if row and row.get("verified_at") else None,
        }

    def _openai(self, user_id: str, prompt: str, *, web_search: bool) -> tuple[str, list[dict[str, str]], str]:
        row = self._profiles.openai_connection(user_id)
        key = self._security.decrypt(row["api_key_ciphertext"]) if row else ""
        issue = _connection_issue(row, key)
        if issue:
            raise OpenAIAnalysisError(issue)
        payload: dict[str, Any] = {
            "model": row["model_id"],
            "input": prompt,
            "store": False,
            "include": ["web_search_call.action.sources"] if web_search else [],
        }
        if row.get("reasoning_effort"):
            payload["reasoning"] = {"effort": row["reasoning_effort"]}
        if row.get("max_output_tokens"):
            payload["max_output_tokens"] = row["max_output_tokens"]
        if web_search:
            payload["tools"] = [{"type": "web_search", "search_context_size": "medium"}]
            payload["tool_choice"] = "required"
        timeout = float(row.get("decision_timeout_sec") or 120)
        try:
            response = httpx.post(
                f"{str(row['base_url']).rstrip('/')}/responses",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=payload, timeout=timeout,
            )
            response.raise_for_status()
            body = response.json()
        except httpx.TimeoutException as exc:
            raise OpenAIAnalysisError(
                "OpenAI did not respond within the allotted time. Please try again later."
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in {401, 403}:
                message = "OpenAI has denied the API key or access to the selected model."
            elif status == 404:
                message = "OpenAI did not find the specified Base URL or the selected model."
            elif status == 429:
                message = "OpenAI has temporarily limited requests or the available limit has been reached."
            else:
                message = f"OpenAI returned HTTP error {status}. Please try again later."
            raise OpenAIAnalysisError(message) from exc
        except httpx.RequestError as exc:
            raise OpenAIAnalysisError(
                "Failed to connect to OpenAI. Check Base URL and network access."
            ) from exc
        except ValueError as exc:
            raise OpenAIAnalysisError("OpenAI returned an incorrect JSON response.") from exc
        if not isinstance(body, dict):
            raise OpenAIAnalysisError("OpenAI returned an incorrect response.")
        text, sources = _output_text(body)
        return text, sources, str(row["model_id"])

    def history(self, user_id: str, limit: int) -> list[dict[str, Any]]:
        return [_public(row) for row in self._analyses.list(user_id, limit)]

    def news(self, user_id: str, symbols: list[str], *, language: str = "en") -> dict[str, Any]:
        normalized = []
        for value in symbols:
            symbol = "".join(ch for ch in value.upper() if ch.isalnum())
            if not symbol.endswith("USDT"):
                symbol += "USDT"
            if symbol not in normalized:
                normalized.append(symbol)
        connection, _ = self._exchange(user_id)
        names = ", ".join(symbol.removesuffix("USDT") for symbol in normalized)
        response_language = {"uk": "Answer in Ukrainian. "}.get(language.lower().split(",")[0].split("-")[0], "Answer in English. ")
        prompt = (
            f"Find and check significant news in the last 24 hours for: {names}. "
            + response_language
            + "Separate proven facts from interpretation, state the time and source, and explain the possible short-term impact without promises of profitability. Give your opinion and analysis of the market situation for each selected coin, clearly separating them from news facts. Finally, give a cautious, practical conclusion for observing the market. Provide links to all facts from the web."
        )
        content, sources, model = self._openai(user_id, prompt, web_search=True)
        row = self._analyses.create(user_id, {
            "kind": "NEWS", "title": f"News: {names}", "period": "24h",
            "exchange": connection["exchange"], "symbols": normalized,
            "content": content, "sources": sources, "model_id": model,
        })
        return _public(row)

    def volatility(self, user_id: str, period: str, *, universe: str = "all",
                   min_age_days: int = 365, min_quote_volume: Decimal = Decimal("100000000"),
                   significant_move_threshold: Decimal = Decimal("0.5"), look_ahead_hours: int = 3,
                   trend_efficiency_threshold: Decimal = Decimal("0.40")) -> dict[str, Any]:
        connection, base_url = self._exchange(user_id)
        if universe not in {"all", "age_liquidity"}:
            raise ValueError("Unknown coin selection mode.")
        if universe != "all" and connection["exchange"] != "BINANCE":
            raise ValueError("The age and liquidity mode is currently only available for Binance.")
        metadata = {"universe": universe, "exchange": connection["exchange"], "period": period}
        details, stats, movements = {}, {}, {}
        if period == "30d":
            metadata["movementAnalysis"] = dict(version=2, rollingWindowsHours=[6,24], quantileMethod="linear",
                trendEfficiencyThreshold=str(trend_efficiency_threshold), recoveryDefinition="maxOppositePriceDeltaOverOriginalPriceDelta",
                recoveryDisplayCap="1", significantMoveThreshold=str(significant_move_threshold),
                lookAheadHours=look_ahead_hours, reversalDefinition="oppositeCloseFromMoveEnd", fullWindowRequired=True,
                candleSource="sameHourlySeriesIncludingCurrentCandle")
        with adapter_type(connection["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(
            base_url=base_url, timeout_seconds=self._exchange_config.request_timeout_seconds,
        ) as client:
            catalog = client.contract_catalog() if universe != "all" else None
            tickers = client.ticker().get("list") or []
            if universe != "all":
                now_ms = int(time.time() * 1000)
                tickers, details, stats = filter_universe(
                    catalog, tickers, now_ms=now_ms, min_age_days=min_age_days,
                    min_quote_volume=min_quote_volume,
                )
                metadata.update(minAgeDays=min_age_days, minQuoteVolume24h=str(min_quote_volume),
                                snapshotAt=now_ms, statistics=stats)
            if period == "24h":
                ranked = []
                for item in tickers:
                    symbol = str(item.get("symbol") or "")
                    if not symbol.endswith("USDT"):
                        continue
                    change = abs(_number(item.get("price24hPcnt")) * Decimal("100"))
                    turnover = _number(item.get("turnover24h"))
                    ranked.append((change, turnover, symbol, item.get("lastPrice")))
                ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
                top = ranked[:30]
                facts_rows = [
                    {"symbol": symbol, "changePct": str(change), "turnoverUsdt": str(turnover),
                     "lastPrice": str(last or "")}
                    for change, turnover, symbol, last in top
                ]
            else:
                liquid = sorted(
                    (item for item in tickers if str(item.get("symbol") or "").endswith("USDT")),
                    key=lambda item: _number(item.get("turnover24h")), reverse=True,
                )[:80]
                if stats:
                    stats["selectedByVolume"] = len(liquid)
                ranked = []
                for item in liquid:
                    symbol = str(item.get("symbol"))
                    candles = client.klines(symbol, "60", 721).get("list") or []
                    closes = [_number(row[4]) for row in candles if isinstance(row, list) and len(row) > 4]
                    closes = [value for value in closes if value > 0]
                    if len(closes) < 2:
                        continue
                    returns = [abs(closes[index] / closes[index - 1] - Decimal("1")) for index in range(1, len(closes))]
                    mean_abs = sum(returns, Decimal("0")) / Decimal(len(returns)) * Decimal("100")
                    ranked.append((mean_abs, symbol, len(closes)))
                    movements[symbol] = movement_metrics(candles,
                        significant_move_threshold=significant_move_threshold, look_ahead_hours=look_ahead_hours,
                        trend_efficiency_threshold=trend_efficiency_threshold)
                ranked.sort(reverse=True)
                top = ranked[:30]
                facts_rows = [
                    {"symbol": symbol, "meanAbsHourlyPct": str(score), "candleCount": count, "movement": movements[symbol]}
                    for score, symbol, count in top
                ]
            if stats:
                stats["calculated"] = len(ranked)
                stats["shown"] = len(top)
                if period == "30d":
                    stats["rejected"]["insufficientCloses"] = len(liquid) - len(ranked)
                for fact in facts_rows:
                    fact.update(details[fact["symbol"]])
        symbols = [row[2] for row in top] if period == "24h" else [row[1] for row in top]
        row = self._analyses.create(user_id, {
            "kind": "VOLATILITY", "title": "Volatility top 30",
            "period": period, "exchange": connection["exchange"], "symbols": symbols,
            "content": "", "sources": [], "model_id": "",
            "facts": facts_rows, "prompt": None, "ai_error": None, "metadata": metadata,
        })
        return _public(row)
