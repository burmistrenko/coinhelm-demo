"""Read-only market sizing, separate from Grid execution and trading history."""
from __future__ import annotations

import hashlib
import json
import math
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from typing import Any

from psycopg.types.json import Jsonb

from .calculator import _lookup_fee
from .exchange.bybit import BybitClient, BybitError, BybitMarketClient
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient
from .exchange.interface import adapter_type
from .models import GridMarketStudyRequest, MultiGridConfigRequest
from .multi_grid import MultiGridService, _decimal, _text, calculate_symbol

METHOD_VERSION = "MARKET_EXCURSION_V1"
BAR_MS = 5 * 60 * 1000
BARS_PER_HOUR = 12
PAGE_SIZE = 1000


def normalize_candles(rows, *, start_ms: int, end_ms: int):
    """Require the complete requested interval; never synthesize missing prices."""
    candles = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            raise ValueError("The market returned an incorrect candle.")
        stamp = int(row[0])
        if stamp < start_ms or stamp + BAR_MS > end_ms:
            continue
        values = tuple(_decimal(value, "candle price") for value in row[1:5])
        opening, high, low, close = values
        if stamp % BAR_MS or min(values) <= 0 or not low <= min(opening, close) <= max(opening, close) <= high:
            raise ValueError("Invalid candle timestamp or OHLC values.")
        candle = (stamp, *values)
        if stamp in candles and candles[stamp] != candle:
            raise ValueError("The exchange returned conflicting candles with the same time.")
        candles[stamp] = candle
    result = sorted(candles.values())
    expected = (end_ms - start_ms) // BAR_MS
    if (len(result) != expected or not result or result[0][0] != start_ms
            or result[-1][0] != end_ms - BAR_MS
            or any(b[0] - a[0] != BAR_MS for a, b in zip(result, result[1:]))):
        raise ValueError("There is not enough continuous history for the selected period. Choose a shorter period.")
    return result


def load_candles(client, symbol: str, *, start_ms: int, end_ms: int):
    cursor, rows = start_ms, []
    # Bound each request to at most PAGE_SIZE bars. Binance can return the
    # earliest bars after startTime whereas Bybit returns the latest before end;
    # a bounded interval is complete under either ordering/selection policy.
    while cursor < end_ms:
        page_end = min(cursor + PAGE_SIZE * BAR_MS, end_ms)
        page = client.klines(symbol, "5", PAGE_SIZE, start_ms=cursor, end_ms=page_end - 1).get("list") or []
        stamps = [int(row[0]) for row in page]
        if stamps and (min(stamps) < cursor or max(stamps) >= page_end):
            raise ValueError("The exchange did not advance the page of historical candles.")
        rows.extend(page)
        cursor = page_end
    return normalize_candles(rows, start_ms=start_ms, end_ms=end_ms)


def market_statistics(candles, *, movement_hours: int, percentile: int):
    horizon = movement_hours * BARS_PER_HOUR
    excursions, ups, downs = [], [], []
    # Historical windows start hourly at the candle's known open. Each window
    # covers precisely horizon closed bars; overlap is disclosed in the result.
    for start in range(0, len(candles) - horizon + 1, BARS_PER_HOUR):
        window = candles[start:start + horizon]
        anchor = window[0][1]
        up = max(Decimal(0), max(c[2] for c in window) / anchor - 1) * 100
        down = max(Decimal(0), 1 - min(c[3] for c in window) / anchor) * 100
        excursions.append(max(up, down))
        ups.append(up)
        downs.append(down)
    if not excursions:
        raise ValueError("The history is shorter than the selected movement window.")
    ordered = sorted(excursions)
    rank = int((Decimal(len(ordered)) * percentile / 100).to_integral_value(rounding=ROUND_CEILING))
    half_width = ordered[max(0, rank - 1)]
    peak = candles[0][4]
    drawdown = Decimal(0)
    log_returns = []
    previous = candles[0][4]
    for candle in candles:
        close = candle[4]
        peak = max(peak, close)
        drawdown = max(drawdown, (peak - close) / peak * 100)
        if candle is not candles[0]:
            log_returns.append(math.log(float(close / previous)))
        previous = close
    daily_rv = math.sqrt(sum(r * r for r in log_returns) / len(log_returns) * 288) * 100 if log_returns else 0
    return {
        "candleIntervalMinutes": 5, "closedCandleCount": len(candles),
        "fromMs": candles[0][0], "toMs": candles[-1][0] + BAR_MS,
        "movementHours": movement_hours, "coveragePercentile": percentile,
        "historicalWindows": len(excursions), "overlappingWindows": True,
        "halfWidthPct": _text(half_width), "targetWidthPct": _text(half_width * 2),
        "empiricalCoveragePct": _text(Decimal(sum(e <= half_width for e in excursions)) / len(excursions) * 100),
        "maxUpwardExcursionPct": _text(max(ups)),
        "maxDownwardExcursionPct": _text(max(downs)),
        "maxCloseDrawdownPct": _text(drawdown),
        "realizedDailyLogVolatilityPct": str(round(daily_rv, 8)),
        "highPrice": _text(max(c[2] for c in candles)), "lowPrice": _text(min(c[3] for c in candles)),
    }


def size_grid(inputs: GridMarketStudyRequest, facts, stats):
    """Choose maximum feasible even count at the market-derived fixed width.

    This maximizes feasible density, not returns. Production preflight is still
    required and no margin/exposure is reserved here.
    """
    width = _decimal(stats["targetWidthPct"], "market width")
    if width <= 0 or width >= 200:
        return None, [{"gridCount": None, "blockers": ["The market range does not allow a valid LONG grid with positive prices."]}]
    candidates = []
    for count in range(4, 41, 2):
        config = MultiGridConfigRequest.model_validate({
            "symbols": [{"symbol": inputs.symbol, "investmentUsdt": str(inputs.margin_usdt)}],
            "leverage": str(inputs.leverage), "gridCount": count,
            "rangeMode": "MANUAL", "rangePct": str(width),
            "minNetProfitUsdt": str(inputs.minimum_net_usdt),
        })
        plan = calculate_symbol(config, config.symbols[0], facts)
        prices = [Decimal(p) for p in plan["prices"]]
        quantity = Decimal(plan["qtyPerCell"])
        instrument = facts["instrument"]
        lot = instrument["lotSizeFilter"]
        price_filter = instrument["priceFilter"]
        if any(p <= 0 or p * quantity < Decimal(str(lot["minNotionalValue"])) for p in prices):
            plan["blockers"].append("The order notional at one of the levels is below the exchange minimum.")
        for field, compare in (("minPrice", lambda p, b: p < b), ("maxPrice", lambda p, b: p > b)):
            bound = Decimal(str(price_filter.get(field) or "0"))
            if bound > 0 and any(compare(p, bound) for p in prices):
                plan["blockers"].append("Levels exceed exchange price limits.")
        for field, requested in (("maxOrderQty", quantity), ("maxMktOrderQty", Decimal(plan["initialMarketQty"]))):
            bound = Decimal(str(lot.get(field) or "0"))
            if bound > 0 and requested > bound:
                plan["blockers"].append("The quantity exceeds the exchange order limit.")
        plan["normal"] = not plan["blockers"]
        plan["status"] = "NORMAL" if plan["normal"] else "NOT_NORMAL"
        candidates.append(plan)
    valid = [p for p in candidates if p["normal"]]
    return (valid[-1] if valid else None), candidates


class GridMarketStudyRepository:
    def __init__(self, database):
        self.database = database

    def get(self, user_id, account_id, study_id):
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT id,inputs,result,saved_at,created_at FROM grid_market_studies WHERE id=%s AND user_id=%s AND exchange_connection_id=%s",
                (study_id, user_id, account_id),
            ).fetchone()

    def create(self, user_id, account_id, inputs, result, candles):
        with self.database.connect() as connection:
            connection.execute("""INSERT INTO grid_market_studies
                (id,user_id,exchange_connection_id,symbol,method_version,inputs,result,candles)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING""",
                (str(inputs.request_id), user_id, account_id, inputs.symbol, METHOD_VERSION,
                 Jsonb(inputs.model_dump(mode="json", by_alias=True)), Jsonb(result), Jsonb(candles)))
        row = self.get(user_id, account_id, str(inputs.request_id))
        if not row:
            raise ValueError("The calculation ID has already been used by another request.")
        if row["inputs"] != inputs.model_dump(mode="json", by_alias=True):
            raise ValueError("The calculation ID has already been used with other parameters.")
        return row

    def save(self, user_id, account_id, study_id):
        with self.database.connect() as connection:
            return connection.execute("""UPDATE grid_market_studies SET saved_at=COALESCE(saved_at,now())
                WHERE id=%s AND user_id=%s AND exchange_connection_id=%s
                RETURNING id,inputs,result,saved_at,created_at""", (study_id, user_id, account_id)).fetchone()

    def history(self, user_id, account_id, page):
        with self.database.connect() as connection:
            rows = connection.execute("""SELECT id,symbol,method_version,result,saved_at,created_at
                FROM grid_market_studies WHERE user_id=%s AND exchange_connection_id=%s AND saved_at IS NOT NULL
                ORDER BY saved_at DESC,id LIMIT 21 OFFSET %s""", (user_id, account_id, (page - 1) * 20)).fetchall()
        return {"items": list(rows[:20]), "hasMore": len(rows) > 20, "page": page}


def public_study(row):
    return {**row["result"], "id": str(row["id"]), "saved": row["saved_at"] is not None,
            "calculatedAt": row["created_at"].isoformat(),
            "savedAt": row["saved_at"].isoformat() if row["saved_at"] else None}


class GridMarketStudyService:
    def __init__(self, grid_service: MultiGridService, repository: GridMarketStudyRepository):
        self.grid = grid_service
        self.repository = repository

    def calculate(self, user_id: str, inputs: GridMarketStudyRequest):
        account, base_url, key, secret = self.grid._connection(user_id)
        account_id = str(account["id"])
        existing = self.repository.get(user_id, account_id, str(inputs.request_id))
        if existing:
            if existing["inputs"] != inputs.model_dump(mode="json", by_alias=True):
                raise ValueError("New parameters require a new calculation ID.")
            return public_study(existing)
        config = self.grid._exchange_config
        # Account context is captured once; browser switches cannot retarget reads.
        end_ms = int(time.time() * 1000) // BAR_MS * BAR_MS
        start_ms = end_ms - inputs.history_days * 24 * 60 * 60 * 1000
        with adapter_type(account["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(
            base_url=base_url, timeout_seconds=config.request_timeout_seconds,
        ) as market:
            candles = load_candles(market, inputs.symbol, start_ms=start_ms, end_ms=end_ms)
            ticker = next((r for r in market.ticker(inputs.symbol).get("list") or [] if r.get("symbol") == inputs.symbol), None)
            if not ticker:
                raise ValueError("The exchange did not return the current price of the coin.")
            with adapter_type(account["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
                base_url=base_url, api_key=key, api_secret=secret,
                timeout_seconds=config.request_timeout_seconds, recv_window_ms=config.recv_window_ms,
            ) as private:
                instruments = (private if account["exchange"] == "BINANCE" else market).instrument_info(inputs.symbol).get("list") or []
                instrument = next((r for r in instruments if r.get("symbol") == inputs.symbol), None)
                if not instrument:
                    raise ValueError("The exchange did not return the instrument limits.")
                fee, evidence = _lookup_fee(private, inputs.symbol, account["trading_mode"])
                fee_source = fee.get("source") if fee else None
                if not fee and account["trading_mode"] == "DEMO":
                    if inputs.demo_maker_fee_pct is None or inputs.demo_taker_fee_pct is None:
                        raise ValueError("Demo has not confirmed the fee. Specify maker and taker in additional parameters.")
                    for role, entered in (("maker", inputs.demo_maker_fee_pct), ("taker", inputs.demo_taker_fee_pct)):
                        if entered == 0 and any(Decimal(v) > 0 for v in evidence.get(f"{role}RatesPct", [])):
                            raise ValueError("Zero Demo fee contradicts confirmed executions.")
                    fee = {"makerFeeRate": str(inputs.demo_maker_fee_pct / 100), "takerFeeRate": str(inputs.demo_taker_fee_pct / 100)}
                    fee_source = "USER_DEMO_INPUT"
                if not fee:
                    raise ValueError("The exchange has not confirmed the account fees. The calculation is blocked.")
        stats = market_statistics(candles, movement_hours=inputs.movement_hours, percentile=inputs.coverage_percentile)
        plan, candidates = size_grid(inputs, {"instrument": instrument, "ticker": ticker, "fee": fee, "feeSource": fee_source}, stats)
        raw_candles = [[c[0], *[str(v) for v in c[1:]]] for c in candles]
        warnings = ["Historical coverage does not guarantee future range or profit.",
                    "The maximum permissible density at the calculated width has been selected; profitability has not been optimized.",
                    "Cell NET includes a taker entry and a maker exit; funding and slippage are excluded.",
                    "Price movement windows overlap; the window count does not represent as many independent observations."]
        if stats["historicalWindows"] < 24:
            warnings.append("Few historical windows: the result is especially sensitive to the selected period.")
        if account["exchange"] == "BINANCE":
            warnings.append("fees - Binance personal base rates; the expected BNB discount is not presented as confirmed.")
        result = {
            "methodVersion": METHOD_VERSION, "exchangeAccountId": account_id,
            "exchange": account["exchange"], "tradingMode": account["trading_mode"],
            "symbol": inputs.symbol, "inputs": inputs.model_dump(mode="json", by_alias=True),
            "market": stats, "plan": plan, "normal": plan is not None,
            "evaluatedCandidates": len(candidates),
            "candidates": [{"gridCount": p.get("gridCount"), "normal": p.get("normal", False),
                            "netUsdt": (p.get("worstCell") or {}).get("netUsdt"), "blockers": p["blockers"]} for p in candidates],
            "warnings": warnings,
            "blockers": [] if plan else ["With this width, margin, leverage and minimum NET there is no allowed number of cells (4–40)."],
            "fees": {"makerFeeRate": str(fee["makerFeeRate"]), "takerFeeRate": str(fee["takerFeeRate"]), "source": fee_source},
            "factsCheckedAt": datetime.now(timezone.utc).isoformat(),
            "candlesSha256": hashlib.sha256(json.dumps(raw_candles, separators=(",", ":")).encode()).hexdigest(),
            "requiresFreshCalculator": True,
        }
        return public_study(self.repository.create(user_id, account_id, inputs, result, raw_candles))
