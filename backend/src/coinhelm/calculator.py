from __future__ import annotations

import re
import hashlib
from contextlib import contextmanager
import time
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN
from typing import Any

from .exchange.interface import ExchangeAdapter, adapter_type, watch_connection
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient, instrument_blockers
from .config import ConfigurationError, ExchangeRuntimeConfig
from .dashboard import ExchangeConnectionError
from .exchange.bybit import (
    BybitClient, BybitError, BybitMarketClient, account_margin_mode,
)
from .models import TradeCalculationRequest, TradePlacementRequest
from .repositories import CalculatorOrderRepository, GridRepository, ProfileRepository
from .security import SecurityService


SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{3,30}$")
ZERO = Decimal("0")
HUNDRED = Decimal("100")
BLOCKING_SUBMISSION_STATUSES = {
    "SUBMITTING", "ENTRY_OPEN", "ACTIVE", "CLOSING_MANUAL", "NEEDS_ATTENTION",
}


class CalculatorConflictError(RuntimeError):
    """The requested order cannot be safely isolated from another owner."""


def _decimal(value: Any, name: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise BybitError(f"Bybit returned an invalid {name}") from exc
    if not result.is_finite():
        raise BybitError(f"Bybit returned an invalid {name}")
    return result


def _post_only_error(inputs: TradeCalculationRequest, book: dict[str, Any]) -> str | None:
    if inputs.order_kind != 'LIMIT':
        return None
    bids, asks = book.get('b') or [], book.get('a') or []
    if not bids or not asks:
        return 'Fresh order book for PostOnly entry is not confirmed. Repeat the calculation.'
    bid, ask = _decimal(bids[0][0], 'bid'), _decimal(asks[0][0], 'ask')
    if not ZERO < bid < ask:
        return 'The correct order book for PostOnly entry has not been confirmed. Repeat the calculation.'
    price = inputs.entry_price
    if price is None:
        return 'For PostOnly, enter the entry price.'
    if inputs.direction == 'SHORT' and price <= bid:
        return f'PostOnly SHORT: entry price must be higher than the best BUY {_text(bid)} USDT. This price crosses the market and will be rejected by the exchange.'
    if inputs.direction == 'LONG' and price >= ask:
        return f'PostOnly LONG: entry price must be lower than the best SELL {_text(ask)} USDT. This price crosses the market and will be rejected by the exchange.'
    return None


def _floor_step(value: Decimal, step: Decimal) -> Decimal:
    if step <= ZERO:
        return ZERO
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def _ceil_step(value: Decimal, step: Decimal) -> Decimal:
    if step <= ZERO:
        return ZERO
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


def protection_prices(
    direction: str,
    entry: Decimal,
    tick: Decimal,
    take_profit_pct: Decimal,
    stop_loss_pct: Decimal,
) -> tuple[Decimal, Decimal | None]:
    """Translate user distances into safe exchange prices for one-way mode."""
    if entry <= ZERO or tick <= ZERO or take_profit_pct <= ZERO or stop_loss_pct < ZERO:
        raise ValueError("Entry, price tick and Take Profit % must be positive; Stop Loss % must be non-negative")
    tp_fraction = take_profit_pct / HUNDRED
    sl_fraction = stop_loss_pct / HUNDRED
    if direction == "LONG":
        take_profit = _ceil_step(entry * (Decimal("1") + tp_fraction), tick)
        stop_loss = _ceil_step(entry * (Decimal("1") - sl_fraction), tick)
    else:
        take_profit = _floor_step(entry * (Decimal("1") - tp_fraction), tick)
        stop_loss = _floor_step(entry * (Decimal("1") + sl_fraction), tick)
    if stop_loss_pct == ZERO:
        stop_loss = None
    if take_profit <= ZERO or (stop_loss is not None and stop_loss <= ZERO):
        raise ValueError("The selected protection percentage produces a non-positive price")
    return take_profit, stop_loss


def _on_step(value: Decimal, step: Decimal) -> bool:
    return step > ZERO and value % step == ZERO


def _text(value: Decimal) -> str:
    return format(value, "f")


def _rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in result.get("list") or [] if isinstance(row, dict)]


def _wallet_facts(wallet: dict[str, Any], margin_mode: str) -> dict[str, str]:
    accounts = _rows(wallet)
    account = accounts[0] if accounts else {}
    coins = [row for row in account.get("coin") or [] if isinstance(row, dict)]
    usdt = next((row for row in coins if row.get("coin") == "USDT"), None)
    if usdt is None:
        raise BybitError("Bybit response does not contain the USDT wallet")

    from .exchange.wallet_cash import usdt_availability
    from .trading_budget import available_after_reservations
    fact=usdt_availability(wallet,wallet.get('exchange','BYBIT'),margin_mode)
    if wallet.get('exchange')!='BINANCE' and margin_mode not in {'ISOLATED_MARGIN','REGULAR_MARGIN','PORTFOLIO_MARGIN'}:
        raise BybitError('The exchange has not confirmed the margin mode.')
    native_available=Decimal(fact['availableUsdt']) if fact['availableUsdt'] is not None else None
    reserve=wallet.get('coinhelmStrategyReserveUsdt',wallet.get('coinhelmNeutralReserveUsdt','0'))
    available=available_after_reservations(native_available,reserve)
    return {
        "equity": _text(_decimal(usdt.get("equity") or "0", "USDT equity")),
        "walletBalance": _text(_decimal(usdt.get("walletBalance") or "0", "USDT wallet balance")),
        "unrealisedPnl": _text(_decimal(usdt.get("unrealisedPnl") or "0", "USDT unrealised PnL")),
        "availableBalance": _text(available) if available is not None else None,
        "nativeAvailableBalance": _text(native_available) if native_available is not None else None,
        "availableBalanceMessage": fact["availableUsdtMessage"] if native_available is None else None,
        "strategyReservedUsdt": _text(Decimal(str(reserve))),
        "availableBalanceBasis": fact["availableUsdtBasis"],
    }


def _position_notional(rows: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for row in rows:
        size = _decimal(row.get("size") or "0", "position size")
        mark = _decimal(row.get("markPrice") or "0", "position mark price")
        total += size * mark
    return total


def _order_notional(rows: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for row in rows:
        quantity = _decimal(row.get("qty") or "0", "order quantity")
        price = _decimal(row.get("price") or "0", "order price")
        total += quantity * price
    return total


def _book_levels(orderbook: dict[str, Any], key: str) -> list[list[str]]:
    levels = []
    for row in orderbook.get(key) or []:
        if isinstance(row, list) and len(row) >= 2:
            levels.append([str(row[0]), str(row[1])])
    return levels


def estimate_calculator_market_close(
    *, direction: str, quantity: Decimal, average_price: Decimal,
    maker_fee_rate: Decimal, taker_fee_rate: Decimal,
    bids: list[list[Any]], asks: list[list[Any]],
    order_kind: str = "LIMIT",
) -> dict[str, Decimal]:
    """Estimate a full reduce-only market close from the visible Bybit depth."""
    if quantity <= ZERO or average_price <= ZERO:
        raise ValueError("Bybit did not return the open position for closing assessment.")
    raw_levels = bids if direction == "LONG" else asks
    parsed: list[tuple[Decimal, Decimal]] = []
    for level in raw_levels:
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            continue
        price = _decimal(level[0], "orderbook price")
        available = _decimal(level[1], "orderbook quantity")
        if price > ZERO and available > ZERO:
            parsed.append((price, available))
    parsed.sort(key=lambda item: item[0], reverse=direction == "LONG")
    remaining = quantity
    exit_notional = ZERO
    for price, available in parsed:
        filled = min(remaining, available)
        exit_notional += price * filled
        remaining -= filled
        if remaining <= ZERO:
            break
    if remaining > ZERO:
        raise ValueError("There is not enough depth in Bybit's fresh order book to assess the closure of the entire position.")
    exit_vwap = exit_notional / quantity
    entry_notional = average_price * quantity
    gross = (
        exit_notional - entry_notional
        if direction == "LONG" else entry_notional - exit_notional
    )
    entry_fee = average_price * quantity * (taker_fee_rate if order_kind == "MARKET" else maker_fee_rate)
    exit_fee = exit_notional * taker_fee_rate
    return {
        "exitVwap": exit_vwap,
        "grossUsdt": gross,
        "estimatedEntryFeeUsdt": entry_fee,
        "estimatedExitFeeUsdt": exit_fee,
        "estimatedNetUsdt": gross - entry_fee - exit_fee,
    }


def _open_interest_facts(result: dict[str, Any]) -> dict[str, str | None]:
    points = sorted(
        _rows(result), key=lambda row: int(row.get("timestamp") or 0),
    )
    if not points:
        return {"value": None, "previousValue": None, "change5mPct": None}
    current = _decimal(points[-1].get("openInterest") or "0", "open interest")
    previous = _decimal(points[-2].get("openInterest") or "0", "open interest") if len(points) > 1 else ZERO
    change = ((current / previous) - Decimal("1")) * HUNDRED if previous > ZERO else None
    return {
        "value": _text(current),
        "previousValue": _text(previous) if previous > ZERO else None,
        "change5mPct": _text(change) if change is not None else None,
    }


def _symbol_conflict(
    symbol: str,
    positions: list[dict[str, Any]],
    orders: list[dict[str, Any]],
    grid_active: bool,
) -> dict[str, Any]:
    position_open = any(
        row.get("symbol") == symbol and _decimal(row.get("size") or "0", "position size") > ZERO
        for row in positions
    )
    order_open = any(row.get("symbol") == symbol for row in orders)
    reasons = []
    if grid_active:
        reasons.append("the coin is occupied by the active Grid")
    if position_open:
        reasons.append("a position has already been opened on the coin")
    if order_open:
        reasons.append("there is already an open order for the coin")
    return {
        "blocked": bool(reasons), "gridActive": grid_active,
        "positionOpen": position_open, "orderOpen": order_open,
        "reasons": reasons,
    }


def _historical_role_evidence(
    result: dict[str, Any], *, maker: bool,
) -> dict[str, Any]:
    candidates: list[tuple[int, dict[str, Any], Decimal]] = []
    for row in _rows(result):
        if str(row.get("execType") or "Trade") != "Trade":
            continue
        is_maker = row.get("isMaker")
        matches_role = (
            is_maker is maker
            or str(is_maker).lower() == ("true" if maker else "false")
        )
        if not matches_role:
            continue
        raw_rate = row.get("feeRate")
        if raw_rate in (None, ""):
            continue
        try:
            rate = Decimal(str(raw_rate))
            observed_at = int(row.get("execTime") or 0)
        except (InvalidOperation, ValueError, TypeError):
            continue
        if not rate.is_finite() or rate < ZERO or rate >= Decimal("1"):
            continue
        candidates.append((observed_at, row, rate))

    rates = sorted({rate for _, _, rate in candidates})
    return {
        "rates": [_text(rate) for rate in rates],
        "ratesPct": [format((rate * HUNDRED).normalize(), "f") for rate in rates],
        "candidates": candidates,
    }


def _historical_taker_evidence(
    result: dict[str, Any], requested_symbol: str,
) -> dict[str, Any]:
    evidence = _historical_role_evidence(result, maker=False)
    rates = evidence["rates"]
    candidates = evidence.pop("candidates")
    if len(rates) != 1:
        return evidence

    observed_at, latest, rate = max(candidates, key=lambda item: item[0])
    source_symbol = str(latest.get("symbol") or requested_symbol)
    evidence["fee"] = {
        "symbol": requested_symbol,
        "takerFeeRate": _text(rate),
        "source": f"history of taker executions Bybit Demo · {source_symbol}",
        "sourceSymbol": source_symbol,
        "observedAt": str(observed_at),
    }
    return evidence


def _historical_fee_evidence(
    result: dict[str, Any], requested_symbol: str,
) -> dict[str, Any]:
    maker = _historical_role_evidence(result, maker=True)
    taker = _historical_role_evidence(result, maker=False)
    evidence = {
        "makerRates": maker["rates"], "makerRatesPct": maker["ratesPct"],
        "takerRates": taker["rates"], "takerRatesPct": taker["ratesPct"],
    }
    if len(maker["rates"]) != 1 or len(taker["rates"]) != 1:
        return evidence
    all_candidates = maker["candidates"] + taker["candidates"]
    observed_at, latest, _ = max(all_candidates, key=lambda item: item[0])
    source_symbol = str(latest.get("symbol") or requested_symbol)
    evidence["fee"] = {
        "symbol": requested_symbol,
        "makerFeeRate": maker["rates"][0],
        "takerFeeRate": taker["rates"][0],
        "source": f"history of maker/taker executions Bybit Demo · {source_symbol}",
        "sourceSymbol": source_symbol,
        "observedAt": str(observed_at),
    }
    return evidence


def _lookup_fee(
    private: BybitClient, symbol: str, trading_mode: str,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    from .exchange.fee_evidence import lookup_fee
    return lookup_fee(private, symbol, trading_mode)


def calculate_trade(
    inputs: TradeCalculationRequest,
    facts: dict[str, Any],
    *,
    now_ms: int,
) -> dict[str, Any]:
    instrument = facts["instrument"]
    ticker = facts["ticker"]
    fee = facts["fee"]
    lot = instrument.get("lotSizeFilter") or {}
    price_filter = instrument.get("priceFilter") or {}
    leverage_filter = instrument.get("leverageFilter") or {}

    tick = _decimal(price_filter.get("tickSize"), "price tick")
    qty_step = _decimal(lot.get("qtyStep"), "quantity step")
    min_qty = _decimal(lot.get("minOrderQty"), "minimum quantity")
    min_notional = _decimal(lot.get("minNotionalValue"), "minimum notional")
    maximum_key = "maxMktOrderQty" if inputs.order_kind == "MARKET" else "maxOrderQty"
    max_qty = _decimal(lot.get(maximum_key), "maximum quantity")
    min_leverage = _decimal(leverage_filter.get("minLeverage"), "minimum leverage")
    max_leverage = _decimal(leverage_filter.get("maxLeverage"), "maximum leverage")
    leverage_step = _decimal(leverage_filter.get("leverageStep"), "leverage step")
    taker_fee_rate = _decimal(fee.get("takerFeeRate"), "taker fee rate")
    maker_fee_rate = _decimal(fee.get("makerFeeRate") or fee.get("takerFeeRate"), "maker fee rate")
    funding_rate = _decimal(ticker.get("fundingRate") or "0", "funding rate")

    if inputs.order_kind == "MARKET":
        price_key = "ask1Price" if inputs.direction == "LONG" else "bid1Price"
        entry = _decimal(ticker.get(price_key), "market entry price")
    else:
        if inputs.entry_price is None:
            raise ValueError("Entry price is required for a limit order")
        entry = inputs.entry_price

    percent_based = inputs.take_profit_pct is not None and inputs.stop_loss_pct is not None
    if percent_based:
        take_profit, stop_loss = protection_prices(
            inputs.direction, entry, tick, inputs.take_profit_pct, inputs.stop_loss_pct,
        )
    else:
        if inputs.take_profit is None or inputs.stop_loss is None:
            raise ValueError("Take Profit and Stop Loss are required")
        take_profit, stop_loss = inputs.take_profit, inputs.stop_loss

    direction = Decimal("1") if inputs.direction == "LONG" else Decimal("-1")
    quantity = _floor_step(inputs.margin_usdt * inputs.leverage / entry, qty_step)
    notional = quantity * entry
    actual_margin = notional / inputs.leverage
    gross_tp = direction * (take_profit - entry) * quantity
    gross_sl = direction * (stop_loss - entry) * quantity if stop_loss is not None else None
    entry_fee_rate = maker_fee_rate if inputs.order_kind == "LIMIT" else taker_fee_rate
    entry_fee = notional * entry_fee_rate
    tp_fee = quantity * take_profit * maker_fee_rate
    sl_fee = quantity * stop_loss * taker_fee_rate if stop_loss is not None else None

    interval_minutes = int(instrument.get("fundingInterval") or 0)
    next_funding_ms = int(ticker.get("nextFundingTime") or 0)
    horizon_end = now_ms + inputs.funding_hours * 60 * 60 * 1000
    funding_events = 0
    if interval_minutes > 0 and next_funding_ms > 0 and next_funding_ms <= horizon_end:
        funding_events = 1 + (horizon_end - next_funding_ms) // (interval_minutes * 60 * 1000)
    costly_rate = max(ZERO, funding_rate if inputs.direction == "LONG" else -funding_rate)
    funding_cost = notional * costly_rate * funding_events

    net_tp = gross_tp - entry_fee - tp_fee - funding_cost
    planned_loss = max(ZERO, -gross_sl) + entry_fee + sl_fee + funding_cost if gross_sl is not None else None
    risk_reward = (net_tp / planned_loss if planned_loss > ZERO else ZERO) if planned_loss is not None else None
    from .trading_budget import capital_required
    capital_reserved = capital_required(actual_margin, entry_fee, max(tp_fee, sl_fee or ZERO), funding_cost)
    break_even = ZERO
    if quantity > ZERO:
        if inputs.direction == "LONG" and taker_fee_rate < Decimal("1"):
            break_even = (quantity * entry + entry_fee + funding_cost) / (quantity * (Decimal("1") - taker_fee_rate))
        elif inputs.direction == "SHORT":
            break_even = (quantity * entry - entry_fee - funding_cost) / (quantity * (Decimal("1") + taker_fee_rate))

    tp_distance_pct = abs(take_profit - entry) / entry * HUNDRED
    sl_distance_pct = abs(stop_loss - entry) / entry * HUNDRED if stop_loss is not None else None
    wallet = facts.get("wallet")
    margin_mode = str(facts.get("marginMode") or "")
    wallet_facts = _wallet_facts(wallet, margin_mode) if wallet else None
    equity = _decimal(wallet_facts["equity"], "USDT equity") if wallet_facts else ZERO
    available_confirmed = wallet_facts is not None and wallet_facts["availableBalance"] is not None
    available = _decimal(wallet_facts["availableBalance"], "available USDT") if available_confirmed else ZERO

    blockers: list[str] = []
    warnings: list[str] = []
    if inputs.direction == "LONG" and not (take_profit > entry and (stop_loss is None or entry > stop_loss)):
        blockers.append("For LONG, Take Profit must be above the entry, and Stop Loss must be below the entry")
    if inputs.direction == "SHORT" and not (take_profit < entry and (stop_loss is None or entry < stop_loss)):
        blockers.append("For SHORT, Take Profit must be below the entry, and Stop Loss must be above the entry")
    for label, value in (("Entry price", entry), ("Take Profit", take_profit), ("Stop Loss", stop_loss)):
        if value is not None and not _on_step(value, tick):
            blockers.append(f"{label} must match the Bybit price step {_text(tick)}")
    if inputs.leverage < min_leverage or inputs.leverage > max_leverage or not _on_step(inputs.leverage, leverage_step):
        blockers.append(
            f"The leverage should be from {_text(min_leverage)} to {_text(max_leverage)} with step {_text(leverage_step)}"
        )
    if quantity < min_qty:
        blockers.append(f"Quantity below minimum Bybit {_text(min_qty)}")
    if quantity > max_qty:
        blockers.append(f"Quantity exceeds maximum Bybit {_text(max_qty)}")
    if notional < min_notional:
        blockers.append(f"notional below minimum Bybit {_text(min_notional)} USDT")
    blockers.extend(instrument_blockers(instrument, leverage=inputs.leverage, notional=notional, quantity=quantity, market=inputs.order_kind == "MARKET"))
    if wallet_facts and not available_confirmed:
        blockers.append(wallet_facts["availableBalanceMessage"] or "The exchange has not confirmed available USDT for the new trade.")
    elif wallet_facts and capital_reserved > available:
        blockers.append(
            f"For the reserve you need {_text(capital_reserved)} USDT, and only {_text(available)} USDT is free"
        )
    if net_tp <= ZERO:
        warnings.append("After expenses are taken into account, the Take Profit scenario does not make a profit")
    if stop_loss is None:
        warnings.append("Stop Loss is disabled: there is no automatic exit to limit losses; loss at SL and the reward-to-risk ratio have not been calculated.")
    if risk_reward is not None and risk_reward < Decimal("1"):
        warnings.append("The reward-to-risk ratio is below 1. This is a warning, not a block on the trade.")

    return {
        "inputs": inputs.model_dump(by_alias=True, mode="json"),
        "facts": {
            "observedAt": str(now_ms),
            "entryPrice": _text(entry),
            "takeProfitPrice": _text(take_profit),
            "stopLossPrice": _text(stop_loss) if stop_loss is not None else None,
            "stopLossEnabled": stop_loss is not None,
            "protectionBasis": "PERCENT_FROM_ENTRY" if percent_based else "ABSOLUTE_PRICE",
            "tickSize": _text(tick),
            "qtyStep": _text(qty_step),
            "minOrderQty": _text(min_qty),
            "minNotionalValue": _text(min_notional),
            "makerFeeRate": _text(maker_fee_rate),
            "takerFeeRate": _text(taker_fee_rate),
            "entryFeeRole": "maker" if inputs.order_kind == "LIMIT" else "taker",
            "takeProfitFeeRole": "maker",
            "stopLossFeeRole": "taker" if stop_loss is not None else None,
            "feeSource": str(fee.get("source") or "Account-specific Bybit fee rate"),
            "fundingRate": _text(funding_rate),
            "fundingIntervalMinutes": interval_minutes,
            "nextFundingTime": str(next_funding_ms),
        },
        "economics": {
            "quantity": _text(quantity),
            "notional": _text(notional),
            "margin": _text(actual_margin),
            "entryFee": _text(entry_fee),
            "takeProfitFee": _text(tp_fee),
            "stopLossFee": _text(sl_fee) if sl_fee is not None else None,
            "fundingEvents": int(funding_events),
            "fundingCost": _text(funding_cost),
            "grossAtTakeProfit": _text(gross_tp),
            "grossAtStopLoss": _text(gross_sl) if gross_sl is not None else None,
            "netAtTakeProfit": _text(net_tp),
            "plannedLossAtStopLoss": _text(planned_loss) if planned_loss is not None else None,
            "riskReward": _text(risk_reward) if risk_reward is not None else None,
            "capitalReserved": _text(capital_reserved),
            "breakEvenPrice": _text(break_even) if break_even > ZERO else None,
            "takeProfitDistancePct": _text(tp_distance_pct),
            "stopLossDistancePct": _text(sl_distance_pct) if sl_distance_pct is not None else None,
            "riskPctOfEquity": _text(planned_loss / equity * HUNDRED) if equity > ZERO and planned_loss is not None else None,
            "reservedPctOfEquity": _text(capital_reserved / equity * HUNDRED) if equity > ZERO else None,
            "availableAfterOrder": _text(available - capital_reserved) if available_confirmed else None,
            "totalCostAtTakeProfit": _text(entry_fee + tp_fee + funding_cost),
            "totalCostAtStopLoss": _text(entry_fee + sl_fee + funding_cost) if sl_fee is not None else None,
        },
        "wallet": wallet_facts,
        "blockers": blockers,
        "warnings": warnings,
    }


class CalculatorService:
    def __init__(
        self,
        profiles: ProfileRepository,
        security: SecurityService,
        config: ExchangeRuntimeConfig,
        orders: CalculatorOrderRepository | None = None,
        grids: GridRepository | None = None,
    ) -> None:
        self._profiles = profiles
        self._security = security
        self._config = config
        self._orders = orders
        self._grids = grids

    def _connection(self, user_id: str) -> tuple[dict[str, Any], str, str, str]:
        selector = getattr(self._profiles, "selected_exchange_connection", None)
        row = selector(user_id, "CALCULATOR") if selector else self._profiles.exchange_connection(user_id)
        if not row:
            raise ExchangeConnectionError("Select an exchange account on the Calculator tab.")
        try:
            base_url = self._config.base_url_for(row["exchange"], row["trading_mode"])
        except ConfigurationError as exc:
            raise ExchangeConnectionError(str(exc)) from exc
        key = self._security.decrypt(row["api_key_ciphertext"])
        secret = self._security.decrypt(row["api_secret_ciphertext"])
        if not key or not secret:
            raise ExchangeConnectionError("Exchange API key and secret are missing")
        return row, base_url, key, secret

    def _active_grid_symbol(self, user_id: str, symbol: str, connection_id: str | None) -> Any:
        if not self._grids:
            return None
        try:
            return self._grids.active_symbol(user_id, symbol, connection_id)
        except TypeError:
            # Compatibility for small repository stubs used by pure unit tests.
            return self._grids.active_symbol(user_id, symbol)

    def _apply_neutral_conflict(self, conflict: dict[str, Any], account_id: str, symbol: str) -> None:
        database = getattr(self._grids, 'database', None)
        if database is None:
            return
        from .grid_neutral_portfolio import claimed_symbols
        if symbol in claimed_symbols(database, account_id):
            conflict['blocked'] = True
            conflict['neutralActive'] = True
            conflict['reasons'].append(f'{symbol} pair is occupied by Neutral Grid')

    @staticmethod
    def _entry_enabled(row: dict[str, Any]) -> bool:
        return row['trading_mode'] == 'DEMO' or (
            row['trading_mode'] == 'LIVE' and row.get('live_trading_enabled') is True
            and row.get('verification_status') == 'ok'
        )

    def _require_entry_authority(self, user_id: str, original: dict[str, Any]) -> None:
        fresh, *_ = self._connection(user_id)
        if any(fresh.get(k) != original.get(k) for k in ('id', 'exchange', 'trading_mode')):
            raise CalculatorConflictError('The trading account has changed. Recalculate the order.')
        if not self._entry_enabled(fresh):
            raise CalculatorConflictError(
                'LIVE trading is disabled or the account is not verified. Check your trading permission in the “Keys and Connections” section.'
            )

    def _require_no_native_uncertainty(self, user_id: str, original: dict[str, Any], symbol: str) -> None:
        """Demo only: no new Calculator exposure on a coin of this Demo account whose earlier
        ordinary LONG TP/SL change has an unconfirmed native outcome (shared read-only guard, any earlier
        Grid run). Live is unchanged (no query). Read-only; never reorders, reprices or resends anything.
        Small repository stubs without the shared guard (pure unit tests) are not production storage."""
        if original.get('trading_mode') != 'DEMO' or not original.get('id'):
            return
        guard = getattr(self._grids, 'native_protection_uncertainty', None)
        if guard is None:
            return
        held = guard(user_id, str(original['id']), symbol)
        if held:
            from .grid_protection_admission import entry_hold_text
            raise CalculatorConflictError(entry_hold_text(symbol))

    def _latest_submission(
        self, user_id: str, connection_id: str, symbol: str,
    ) -> dict[str, Any] | None:
        if self._orders is None or not connection_id:
            return None
        return self._orders.latest_for_symbol(user_id, connection_id, symbol)

    @staticmethod
    def _submission_response(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not row:
            return None
        status = str(row.get("status") or "")
        error = str(row.get("error_text") or "")
        if status == "ENTRY_CANCELLED" and error == "Bybit canceled the PostOnly entry because it could not remain a maker order.":
            error = "entry canceled or rejected by Bybit. The exact reason is not stored; PostOnly's previous explanation was not confirmed by the exchange code."
        created_at = row.get("created_at")
        updated_at = row.get("updated_at")
        return {
            "requestId": str(row.get("id") or ""),
            "orderLinkId": str(row.get("order_link_id") or ""),
            "exchangeOrderId": str(row.get("exchange_order_id") or ""),
            "symbol": str(row.get("symbol") or ""),
            "direction": str(row.get("direction") or ""),
            "status": status,
            "error": error,
            "createdAt": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or ""),
            "updatedAt": updated_at.isoformat() if hasattr(updated_at, "isoformat") else str(updated_at or ""),
            "blocking": status in BLOCKING_SUBMISSION_STATUSES,
        }

    @contextmanager
    def _display_client(self, connection, *, public, **kwargs):
        from .ui_reads import OperationReads
        kind = adapter_type(connection['exchange'],
            bybit=BybitMarketClient if public else BybitClient,
            binance=BinanceMarketClient if public else BinanceFuturesClient)
        with kind(**kwargs) as client:
            if not public:
                watch_connection(client, getattr(self._profiles, 'database', None), connection)
            cache = getattr(self, '_ui_reads', None)
            scope = (str(connection.get('id')),connection['exchange'],connection['trading_mode'],kwargs['base_url'],public,hashlib.sha256(kwargs.get('api_key','').encode()).digest())
            yield client if cache is None else OperationReads(client, cache, scope)

    def ui_snapshot(self, user_id: str, symbol: str) -> dict[str, Any]:
        self._ui_reads = {}
        try:
            context = self.context(user_id, symbol)
            position = None
            submission = context.get('submission') or {}
            if submission.get('status') in {'ACTIVE','CLOSING_MANUAL','ENTRY_OPEN','NEEDS_ATTENTION'}:
                try:
                    position = self.position_close_quote(user_id, symbol)
                except CalculatorConflictError:
                    pass  # Entry pending or native position already closed.
            return {'context':context,'position':position}
        finally:
            self._ui_reads = None

    def context(self, user_id: str, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(symbol):
            raise ValueError("Symbol must contain only uppercase letters and digits")
        row, base_url, key, secret = self._connection(user_id)
        with self._display_client(row, public=True, base_url=base_url, timeout_seconds=self._config.request_timeout_seconds) as market:
            instruments = _rows(market.instrument_info(symbol))
            tickers = _rows(market.ticker(symbol))
            orderbook = market.orderbook(symbol, limit=50)
            try:
                open_interest = market.open_interest(symbol, interval="5min", limit=2)
            except BybitError:
                open_interest = {"list": []}
        with self._display_client(row, public=False, 
            base_url=base_url, api_key=key, api_secret=secret,
            timeout_seconds=self._config.request_timeout_seconds,
            recv_window_ms=self._config.recv_window_ms,
        ) as private:
            if row["exchange"] == "BINANCE":
                instruments = _rows(private.instrument_info(symbol))
            wallet = private.wallet_balance()
            database=getattr(self._grids,'database',None)
            if database is not None:
                from .grid_neutral_portfolio import reserved
                wallet={**wallet,'coinhelmStrategyReserveUsdt':str(reserved(database,str(row['id']),ordinary=True,client=private))}
            margin_mode = account_margin_mode(private.account_info())
            if row['exchange'] == 'BINANCE':
                margin_mode = private.symbol_margin_mode(symbol)
            positions = _rows(private.positions())
            orders = _rows(private.open_orders())
            fee, fee_evidence = _lookup_fee(private, symbol, row["trading_mode"])
        instrument = next((item for item in instruments if item.get("symbol") == symbol), None)
        ticker = next((item for item in tickers if item.get("symbol") == symbol), None)
        if not instrument or not ticker:
            raise BybitError("Bybit did not return all required calculator context")
        grid_active = bool(self._active_grid_symbol(user_id, symbol, str(row.get("id"))))
        active_positions = [item for item in positions if _decimal(item.get("size") or "0", "position size") > ZERO]
        conflict = _symbol_conflict(symbol, active_positions, orders, grid_active)
        self._apply_neutral_conflict(conflict, str(row.get("id")), symbol)
        submission_row = self._latest_submission(user_id, str(row.get("id") or ""), symbol)
        submission = self._submission_response(submission_row)
        if submission and submission["blocking"]:
            conflict["blocked"] = True
            conflict["reasons"].append(
                f"the previous Calculator submission has the status {submission['status']}"
            )
        wallet_facts = _wallet_facts(wallet, margin_mode)
        return {
            "observedAt": str(int(time.time() * 1000)),
            "account": {
                "exchange": row["exchange"], "tradingMode": row["trading_mode"],
                "liveTradingEnabled": self._entry_enabled(row),
                "marginMode": margin_mode,
                **wallet_facts,
                "positionsCount": len(active_positions), "openOrdersCount": len(orders),
                "positionsNotional": _text(_position_notional(active_positions)),
                "openOrdersNotional": _text(_order_notional(orders)),
            },
            "market": {
                key: str(ticker.get(key) or "") for key in (
                    "lastPrice", "markPrice", "indexPrice", "bid1Price", "ask1Price",
                    "highPrice24h", "lowPrice24h", "volume24h", "turnover24h",
                    "openInterest", "openInterestValue", "fundingRate", "nextFundingTime",
                )
            },
            "openInterest": _open_interest_facts(open_interest),
            "orderbook": {
                "observedAt": str(orderbook.get("ts") or ""),
                "bids": _book_levels(orderbook, "b"), "asks": _book_levels(orderbook, "a"),
            },
            "instrument": {
                "tickSize": str((instrument.get("priceFilter") or {}).get("tickSize") or ""),
                "qtyStep": str((instrument.get("lotSizeFilter") or {}).get("qtyStep") or ""),
                "fundingIntervalMinutes": int(instrument.get("fundingInterval") or 0),
            },
            "fee": {
                "makerFeeRate": str((fee or {}).get("makerFeeRate") or ""),
                "takerFeeRate": str((fee or {}).get("takerFeeRate") or ""),
                "source": str((fee or {}).get("source") or ""),
                "sourceSymbol": str((fee or {}).get("sourceSymbol") or ""),
                "observedAt": str((fee or {}).get("observedAt") or ""),
                "historicalMakerRatesPct": fee_evidence.get("makerRatesPct") or [],
                "historicalTakerRatesPct": fee_evidence.get("takerRatesPct") or [],
            },
            "conflict": conflict,
            "submission": submission,
        }

    def calculate(self, user_id: str, inputs: TradeCalculationRequest) -> dict[str, Any]:
        symbol = inputs.symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(symbol):
            raise ValueError("Symbol must contain only uppercase letters and digits")
        inputs = inputs.model_copy(update={"symbol": symbol})
        row, base_url, key, secret = self._connection(user_id)
        with adapter_type(row["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(base_url=base_url, timeout_seconds=self._config.request_timeout_seconds) as market:
            instruments = market.instrument_info(symbol).get("list") or []
            tickers = market.ticker(symbol).get("list") or []
            orderbook = market.orderbook(symbol, limit=50)
        with adapter_type(row["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
            base_url=base_url,
            api_key=key,
            api_secret=secret,
            timeout_seconds=self._config.request_timeout_seconds,
            recv_window_ms=self._config.recv_window_ms,
        ) as private:
            if row["exchange"] == "BINANCE":
                instruments = _rows(private.instrument_info(symbol))
            wallet = private.wallet_balance()
            database=getattr(self._grids,'database',None)
            if database is not None:
                from .grid_neutral_portfolio import reserved
                wallet={**wallet,'coinhelmStrategyReserveUsdt':str(reserved(database,str(row['id']),ordinary=True,client=private))}
            margin_mode = account_margin_mode(private.account_info())
            if row['exchange'] == 'BINANCE':
                margin_mode = private.symbol_margin_mode(symbol)
                if margin_mode != 'ISOLATED_MARGIN':
                    raise ValueError(f'{symbol}: For Binance Calculator, select Isolated Margin in Binance.')
            positions = _rows(private.positions())
            orders = _rows(private.open_orders())
            fee, fee_evidence = _lookup_fee(private, symbol, row["trading_mode"])
        instrument = next((item for item in instruments if item.get("symbol") == symbol), None)
        ticker = next((item for item in tickers if item.get("symbol") == symbol), None)
        if not instrument or not ticker:
            raise BybitError("Bybit did not return all required calculator facts")
        if fee is None:
            raise BybitError("The exchange and fill history did not confirm maker/taker rates. Calculation is blocked.")
        fee = {**fee, "source": fee.get("source") or "Account-specific Bybit fee rate"}
        if instrument.get("status") != "Trading" or instrument.get("settleCoin") != "USDT":
            raise ValueError("The calculator supports trading linear USDT instruments only")
        quote = calculate_trade(
            inputs, {
                "instrument": instrument, "ticker": ticker, "fee": fee,
                "wallet": wallet, "marginMode": margin_mode, "orderbook": orderbook,
            },
            now_ms=int(time.time() * 1000),
        )
        maker_error = _post_only_error(inputs, orderbook)
        if maker_error:
            quote['blockers'].append(maker_error)
        conflict = _symbol_conflict(
            symbol,
            [item for item in positions if _decimal(item.get("size") or "0", "position size") > ZERO],
            orders,
            bool(self._active_grid_symbol(user_id, symbol, str(row.get("id")))),
        )
        self._apply_neutral_conflict(conflict, str(row.get("id")), symbol)
        submission = self._submission_response(
            self._latest_submission(user_id, str(row.get("id") or ""), symbol)
        )
        if submission and submission["blocking"]:
            conflict["blocked"] = True
            conflict["reasons"].append(
                f"the previous Calculator submission has the status {submission['status']}"
            )
        if conflict["blocked"]:
            quote["blockers"].append(
                f"{symbol} cannot be used: " + "; ".join(conflict["reasons"]) + "."
            )
        quote["conflict"] = conflict
        quote["orderbook"] = {
            "observedAt": str(orderbook.get("ts") or ""),
            "bids": _book_levels(orderbook, "b"), "asks": _book_levels(orderbook, "a"),
        }
        quote["account"] = {
            "exchange": row["exchange"], "tradingMode": row["trading_mode"],
                "liveTradingEnabled": self._entry_enabled(row),
            "marginMode": margin_mode,
        }
        return quote

    def position_close_quote(self, user_id: str, symbol: str) -> dict[str, Any]:
        if self._orders is None:
            raise RuntimeError("Calculator order persistence is not configured")
        normalized = symbol.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(normalized):
            raise ValueError("Symbol must contain only uppercase letters and digits")
        connection, base_url, key, secret = self._connection(user_id)
        connection_id = str(connection.get("id") or "")
        order = self._orders.active_for_symbol(user_id, connection_id, normalized)
        if not order:
            raise CalculatorConflictError("No active Calculator position was found for this coin.")
        with self._display_client(connection, public=True, 
            base_url=base_url, timeout_seconds=self._config.request_timeout_seconds,
        ) as market:
            orderbook = market.orderbook(normalized, limit=50)
            instruments = _rows(market.instrument_info(normalized))
            instrument = next((row for row in instruments if row.get("symbol") == normalized), {})
        with self._display_client(connection, public=False, 
            base_url=base_url, api_key=key, api_secret=secret,
            timeout_seconds=self._config.request_timeout_seconds,
            recv_window_ms=self._config.recv_window_ms,
        ) as private:
            positions = _rows(private.position(normalized))
            fee, _ = _lookup_fee(private, normalized, connection["trading_mode"])
        position = next(
            (
                item for item in positions
                if item.get("symbol") == normalized
                and _decimal(item.get("size") or "0", "position size") > ZERO
            ),
            None,
        )
        if not position:
            raise CalculatorConflictError("There is no longer an open Calculator position on Bybit.")
        expected_side = "Buy" if order["direction"] == "LONG" else "Sell"
        if position.get("side") and position.get("side") != expected_side:
            raise CalculatorConflictError("The position side does not match the Calculator order.")
        quantity = _decimal(position.get("size"), "position size")
        average = _decimal(position.get("avgPrice"), "average entry price")
        saved_facts = (order.get("quote_payload") or {}).get("facts") or {}
        fresh_maker = (fee or {}).get("makerFeeRate")
        fresh_taker = (fee or {}).get("takerFeeRate")
        maker_raw = fresh_maker if fresh_maker not in (None, "") else saved_facts.get("makerFeeRate")
        taker_raw = fresh_taker if fresh_taker not in (None, "") else saved_facts.get("takerFeeRate")
        if maker_raw in (None, "") or taker_raw in (None, ""):
            raise BybitError("There are no confirmed maker/taker fees to evaluate closure.")
        maker = _decimal(maker_raw, "maker fee rate")
        taker = _decimal(taker_raw, "taker fee rate")
        estimate = estimate_calculator_market_close(
            direction=str(order["direction"]), quantity=quantity, average_price=average,
            maker_fee_rate=maker, taker_fee_rate=taker,
            order_kind=str(order.get("order_kind") or "LIMIT"),
            bids=list(orderbook.get("b") or []), asks=list(orderbook.get("a") or []),
        )
        return {
            "orderId": str(order["id"]),
            "symbol": normalized,
            "direction": str(order["direction"]),
            "status": str(order["status"]),
            "observedAtMs": int(orderbook.get("ts") or time.time() * 1000),
            "quantity": _text(quantity),
            "averagePrice": _text(average),
            "tickSize": str((instrument.get("priceFilter") or {}).get("tickSize") or ""),
            "originalTakeProfitPct": (order.get("quote_payload") or {}).get("inputs", {}).get("takeProfitPct"),
            "originalStopLossPct": (order.get("quote_payload") or {}).get("inputs", {}).get("stopLossPct"),
            "protectionOverrides": list(((order.get("quote_payload") or {}).get("positionProtection") or {}).keys()),
            "markPrice": str(position.get("markPrice") or ""),
            "unrealisedPnlUsdt": str(position.get("unrealisedPnl") or "0"),
            "stopLoss": str(position.get("stopLoss") or ""),
            "takeProfit": _text(Decimal(str(order.get("take_profit_price") or "0"))),
            "liquidationPrice": str(position.get("liqPrice") or ""),
            "closeSide": "Sell" if order["direction"] == "LONG" else "Buy",
            "exitVwap": _text(estimate["exitVwap"]),
            "grossUsdt": _text(estimate["grossUsdt"]),
            "estimatedEntryFeeUsdt": _text(estimate["estimatedEntryFeeUsdt"]),
            "entryFeeRole": "taker" if order.get("order_kind") == "MARKET" else "maker",
            "estimatedExitFeeUsdt": _text(estimate["estimatedExitFeeUsdt"]),
            "estimatedNetUsdt": _text(estimate["estimatedNetUsdt"]),
            "makerFeeRate": _text(maker),
            "takerFeeRate": _text(taker),
            "feeSource": str((fee or {}).get("source") or saved_facts.get("feeSource") or "saved trade calculation"),
            "tradingMode": connection["trading_mode"],
            "estimateExcludes": ["FUNDING", "PRICE_MOVEMENT_AFTER_QUOTE"],
        }

    def close_position(self, user_id: str, order_id: str) -> dict[str, Any]:
        if self._orders is None or self._grids is None:
            raise RuntimeError("Calculator order persistence is not configured")
        connection, _, _, _ = self._connection(user_id)
        connection_id = str(connection.get("id") or "")
        order = self._orders.by_id(user_id, order_id)
        if not order or str(order.get("exchange_connection_id") or "") != connection_id:
            raise CalculatorConflictError("The Calculator position was not found on the selected account.")
        quote = self.position_close_quote(user_id, str(order["symbol"]))
        if quote["orderId"] != order_id:
            raise CalculatorConflictError("The active position does not belong to the selected Calculator order.")
        if not self._grids.worker_online():
            raise CalculatorConflictError(
                "The trading command service is currently unavailable. Closing was not submitted."
            )
        _, command_id = self._orders.request_manual_close(user_id, order_id, connection_id)
        return {
            "ok": True, "commandId": command_id, "orderId": order_id,
            "symbol": str(order["symbol"]), "status": "CLOSING_MANUAL",
            "message": "The complete reduce-only Market-closing command has been accepted.",
        }

    @staticmethod
    def _order_response(row: dict[str, Any], *, idempotent: bool = False) -> dict[str, Any]:
        return {
            "ok": row["status"] in {"SUBMITTED", "ENTRY_OPEN", "ACTIVE"},
            "idempotent": idempotent,
            "order": {
                "requestId": str(row["id"]),
                "orderId": row.get("exchange_order_id") or "",
                "orderLinkId": row["order_link_id"],
                "symbol": row["symbol"],
                "direction": row["direction"],
                "orderKind": row["order_kind"],
                "status": row["status"],
                "initiator": "CALCULATOR",
            },
        }

    def place(self, user_id: str, payload: TradePlacementRequest) -> dict[str, Any]:
        if self._orders is None or self._grids is None:
            raise RuntimeError("Calculator order persistence is not configured")
        request_id = str(payload.request_id)
        existing = self._orders.by_id(user_id, request_id)
        if existing:
            if existing["status"] in {"SUBMITTED", "ENTRY_OPEN", "ACTIVE"}:
                return self._order_response(existing, idempotent=True)
            raise CalculatorConflictError(
                "Previous submission of this order requires verification. A new order has not been created."
            )

        inputs = payload.inputs.model_copy(update={"symbol": payload.inputs.symbol.strip().upper()})
        if inputs.order_kind == "LIMIT" and inputs.entry_price is None:
            raise CalculatorConflictError(
                "For Limit PostOnly, enter the entry price and recalculate."
            )
        if inputs.take_profit_pct is None or inputs.stop_loss_pct is None:
            raise CalculatorConflictError(
                "To send, specify Take Profit and Stop Loss as a percentage of the actual entry."
            )
        row, base_url, key, secret = self._connection(user_id)
        self._require_entry_authority(user_id, row)
        previous = self._submission_response(
            self._latest_submission(user_id, str(row.get("id") or ""), inputs.symbol)
        )
        if previous and previous["blocking"]:
            raise CalculatorConflictError(
                f"The previous submission {previous['requestId']} has status {previous['status']}. A new order has not been created."
            )
        if not self._grids.worker_online():
            raise CalculatorConflictError(
                "The position-management service is not running. Entry is blocked because maker Take Profit cannot be placed after the entry fills."
            )
        if self._active_grid_symbol(user_id, inputs.symbol, str(row.get("id"))):
            raise CalculatorConflictError(
                f"{inputs.symbol} is already in use by Grid. Choose a different coin to prevent positions from merging."
            )
        self._require_no_native_uncertainty(user_id, row, inputs.symbol)  # before any client

        quote = self.calculate(user_id, inputs)
        if quote["blockers"]:
            raise ValueError("; ".join(quote["blockers"]))

        order_link_id = f"chcalc{payload.request_id.hex[:28]}"
        side = "Buy" if inputs.direction == "LONG" else "Sell"
        with adapter_type(row["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
            base_url=base_url, api_key=key, api_secret=secret,
            timeout_seconds=self._config.request_timeout_seconds,
            recv_window_ms=self._config.recv_window_ms,
        ) as private:
            positions = private.position(inputs.symbol).get("list") or []
            active_position = next(
                (
                    item for item in positions
                    if item.get("symbol") == inputs.symbol
                    and _decimal(item.get("size") or "0", "position size") > ZERO
                ),
                None,
            )
            open_orders = private.open_orders_for_symbol(inputs.symbol).get("list") or []
            if active_position or open_orders:
                raise CalculatorConflictError(
                    f"There is already a position or open order on {inputs.symbol} on the exchange. Choose another coin to avoid mixing positions from different strategies."
                )

            self._require_entry_authority(user_id, row)
            stored = self._orders.begin(user_id, request_id, {
                "exchange": row["exchange"], "trading_mode": row["trading_mode"],
                "exchange_connection_id": str(row.get("id")) if row.get("id") else None,
                "symbol": inputs.symbol, "direction": inputs.direction,
                "order_kind": inputs.order_kind, "order_link_id": order_link_id,
                "inputs": inputs.model_dump(by_alias=True, mode="json"), "quote": quote,
            })
            if not stored.get("created_now"):
                if stored["status"] == "SUBMITTED":
                    return self._order_response(stored, idempotent=True)
                raise CalculatorConflictError(
                    "This order is already being submitted or needs verification. No duplicate was created."
                )
            try:
                self._require_entry_authority(user_id, row)
                # re-checked after the durable journal row and before the optional leverage
                # write and the order (same positions as the existing authority checks; order unchanged).
                self._require_no_native_uncertainty(user_id, row, inputs.symbol)
                private.set_leverage(inputs.symbol, _text(inputs.leverage))
                self._require_entry_authority(user_id, row)
                self._require_no_native_uncertainty(user_id, row, inputs.symbol)
                if inputs.order_kind == 'LIMIT':
                    maker_error = _post_only_error(inputs, private.orderbook(inputs.symbol, limit=1))
                    if maker_error:
                        raise CalculatorConflictError(maker_error)
                result = private.place_order(
                    symbol=inputs.symbol, side=side,
                    order_type="Market" if inputs.order_kind == "MARKET" else "Limit",
                    quantity=quote["economics"]["quantity"], order_link_id=order_link_id,
                    price=_text(inputs.entry_price) if inputs.order_kind == "LIMIT" else None,
                    time_in_force="PostOnly" if inputs.order_kind == "LIMIT" else None,
                    stop_loss=str(quote["facts"]["stopLossPrice"]) if quote["facts"]["stopLossPrice"] is not None else None,
                )
            except CalculatorConflictError as exc:
                self._orders.mark_entry_cancelled(user_id, request_id, str(exc))
                raise
            except BybitError as exc:
                try:
                    history = private.order_history(inputs.symbol, order_link_id).get("list") or []
                    match = next(
                        (item for item in history if item.get("orderLinkId") == order_link_id),
                        None,
                    )
                except BybitError:
                    match = None
                if match and match.get("orderId"):
                    submitted = self._orders.mark_submitted(
                        user_id, request_id, str(match["orderId"]),
                    )
                    return self._order_response(submitted, idempotent=True)
                if exc.rejected:
                    self._orders.mark_entry_cancelled(user_id, request_id, str(exc))
                    raise CalculatorConflictError(
                        f"The exchange rejected the entry; the order has not been created. {exc}"
                    ) from exc
                self._orders.mark_needs_attention(user_id, request_id, str(exc))
                raise CalculatorConflictError(
                    "The exchange did not confirm the submission outcome. No retry is sent to avoid a duplicate. Check orders on Dashboard."
                ) from exc

        exchange_order_id = str(result.get("orderId") or "")
        if not exchange_order_id:
            self._orders.mark_needs_attention(user_id, request_id, "Exchange response has no orderId")
            raise CalculatorConflictError(
                "The exchange accepted the request without an order ID. The request is not resubmitted; check the Dashboard."
            )
        submitted = self._orders.mark_submitted(user_id, request_id, exchange_order_id)
        return self._order_response(submitted)
