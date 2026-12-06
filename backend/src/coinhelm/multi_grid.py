from __future__ import annotations

import re
import time
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP
from typing import Any
from psycopg.errors import LockNotAvailable

from .exchange.interface import ExchangeAdapter, adapter_type, watch_connection
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient, instrument_blockers
from .config import ConfigurationError, ExchangeRuntimeConfig
from .calculator import _lookup_fee
from .dashboard import ExchangeConnectionError
from .exchange.bybit import (
    BybitClient, BybitError, BybitMarketClient, account_margin_mode,
)
from .models import GridAutomationSettings, MultiGridConfigRequest
from .grid_geometry import request_geometry
from .repositories import GridRepository, ProfileRepository
from .security import SecurityService


ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
KEPT_POSITION_TP_ADVERSE_FILL_PCT = Decimal("0.2")
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{3,30}$")
DEFAULT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def default_config() -> dict[str, Any]:
    return {
        "symbols": [
            {"symbol": symbol, "enabled": True, "investmentUsdt": "0", "stopLossPct": None, "sellStrategy": "POSITION_AVERAGE"}
            for symbol in DEFAULT_SYMBOLS
        ],
        "investmentMode": "PER_SYMBOL",
        "sharedInvestmentUsdt": "0",
        "leverage": "10",
        "gridCount": 8,
        "maxCycles": None,
        "rangeMode": "AUTO",
        "rangePct": None,
        "minNetProfitUsdt": "0.10",
        "takeProfitBufferPct": "0.10",
        "stopLossEnabled": False,
        "stopLossMode": "ALL",
        "stopLossPct": None,
        "demoMakerFeePct": None,
        "demoTakerFeePct": None,
        "autoMarginEnabled": False,
        "automationControls": GridAutomationSettings().model_dump(),
        "buyStreakLimit": None,
        "downsideProtectionEnabled": False,
        "downsideProfitBufferPct": "0",
        "sessionProfitProtectionEnabled": False,
        "sessionProfitActivationRiskPct": "20",
        "sessionProfitRetainPeakPct": "50",
        "sessionProfitMaxGivebackRiskPct": "20",
        "sessionEnoughProfitUsdt": None,
    }


def _decimal(value: Any, label: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid value: {label}") from exc
    if not number.is_finite():
        raise ValueError(f"Invalid value: {label}")
    return number


def _text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if value == ZERO:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _is_invalid_symbol_error(error: BybitError) -> bool:
    message = str(error).lower()
    return "symbol invalid" in message or "invalid symbol" in message


def _snap_down(value: Decimal, step: Decimal) -> Decimal:
    if step <= ZERO:
        return value
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def _snap_up(value: Decimal, step: Decimal) -> Decimal:
    if step <= ZERO:
        return value
    return (value / step).to_integral_value(rounding=ROUND_CEILING) * step


def _kept_position_tp_suggestion(
    *, average: Decimal, quantity: Decimal, taker: Decimal,
    tick: Decimal, mark: Decimal,
) -> dict[str, Decimal]:
    """Estimate a positive remaining-position result after an adverse Market fill."""
    if average <= ZERO or quantity <= ZERO or tick <= ZERO or mark <= ZERO:
        raise ValueError("There is not enough recent position data or price step to select TP.")
    if taker < ZERO or taker >= ONE:
        raise ValueError("Incorrect taker fee for TP selection.")
    adverse_fraction = KEPT_POSITION_TP_ADVERSE_FILL_PCT / HUNDRED
    break_even = average * (ONE + taker) / (ONE - taker)
    # A TP trigger must be above the fresh Mark Price. Round up, then require
    # a strictly positive estimate even after the adverse execution scenario.
    suggested = max(_snap_up(break_even / (ONE - adverse_fraction), tick), _snap_up(mark + tick, tick))
    adverse_fill = suggested * (ONE - adverse_fraction)
    adverse_net = (adverse_fill - average) * quantity - average * quantity * taker - adverse_fill * quantity * taker
    if adverse_net <= ZERO:
        suggested += tick
        adverse_fill = suggested * (ONE - adverse_fraction)
        adverse_net = (adverse_fill - average) * quantity - average * quantity * taker - adverse_fill * quantity * taker
    return {
        "breakEvenPrice": break_even,
        "suggestedTakeProfit": suggested,
        "adverseFillPrice": adverse_fill,
        "adverseNetUsdt": adverse_net,
    }


def _cell_economics(
    entry: Decimal, exit_price: Decimal, quantity: Decimal,
    entry_fee_rate: Decimal, exit_fee_rate: Decimal,
) -> dict[str, Decimal]:
    gross = (exit_price - entry) * quantity
    entry_fee = entry * quantity * entry_fee_rate
    exit_fee = exit_price * quantity * exit_fee_rate
    return {
        "grossUsdt": gross,
        "entryFeeUsdt": entry_fee,
        "exitFeeUsdt": exit_fee,
        "netUsdt": gross - entry_fee - exit_fee,
    }


def estimate_grid_market_close(
    *, quantity: Decimal, average_price: Decimal, grid_profit: Decimal,
    taker_fee_rate: Decimal, bids: list[list[Any]] | None = None,
    asks: list[list[Any]] | None = None,
) -> dict[str, Decimal]:
    if quantity <= ZERO or average_price <= ZERO:
        return {
            "quantity": ZERO, "exitVwap": ZERO, "positionGrossUsdt": ZERO,
            "estimatedEntryFeeUsdt": ZERO, "estimatedExitFeeUsdt": ZERO,
            "positionNetUsdt": ZERO, "totalNetUsdt": grid_profit,
        }
    parsed_levels: list[tuple[Decimal, Decimal]] = []
    short = asks is not None
    for level in (asks if short else bids or []):
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            continue
        price = _decimal(level[0], "order book price")
        available = _decimal(level[1], "order book quantity")
        if price <= ZERO or available <= ZERO:
            continue
        parsed_levels.append((price, available))
    remaining = quantity
    exit_notional = ZERO
    for price, available in sorted(parsed_levels, reverse=not short):
        filled = min(remaining, available)
        exit_notional += filled * price
        remaining -= filled
        if remaining <= ZERO:
            break
    if remaining > ZERO:
        raise ValueError("There is not enough depth in the exchange's fresh order book to assess the closure of the entire position.")
    vwap = exit_notional / quantity
    gross = (average_price - vwap if short else vwap - average_price) * quantity
    # All actual opening/closing fees are already in the cycle cash proof.
    entry_fee = ZERO
    exit_fee = exit_notional * taker_fee_rate
    position_net = gross - entry_fee - exit_fee
    return {
        "quantity": quantity, "exitVwap": vwap, "positionGrossUsdt": gross,
        "estimatedEntryFeeUsdt": entry_fee, "estimatedExitFeeUsdt": exit_fee,
        "positionNetUsdt": position_net, "totalNetUsdt": grid_profit + position_net,
    }


def _close_floor(
    entry: Decimal, quantity: Decimal, target: Decimal,
    entry_fee: Decimal, exit_fee: Decimal,
) -> Decimal:
    denominator = quantity * (ONE - exit_fee)
    if denominator <= ZERO:
        return ZERO
    return (quantity * entry * (ONE + entry_fee) + target) / denominator


def _planned_stop_risk(plan: dict[str, Any], *, direction: int = 1) -> Decimal | None:
    stop = plan.get("stopLossPriceDecimal")
    if stop is None:
        return None
    prices: list[Decimal] = plan["pricesDecimal"]
    half = plan.get("buyCells", plan["gridCount"] // 2)
    qty: Decimal = plan["qtyPerCellDecimal"]
    initial_qty: Decimal = plan["initialMarketQtyDecimal"]
    center: Decimal = plan["centerPriceDecimal"]
    maker: Decimal = plan["makerFeeRateDecimal"]
    taker: Decimal = plan["takerFeeRateDecimal"]
    opening_prices = prices[:half] if direction == 1 else prices[half + 1:]
    entry_value = center * initial_qty + sum((price * qty for price in opening_prices), ZERO)
    fees = center * initial_qty * taker + sum((price * qty * maker for price in opening_prices), ZERO)
    maximum_qty = initial_qty + qty * (half if direction == 1 else len(opening_prices))
    exit_value = maximum_qty * stop
    net = (exit_value - entry_value) * direction - fees - exit_value * taker
    return max(ZERO, -net)


def rebase_symbol_plan(
    symbol_row: dict[str, Any], *, average_entry: Any, tick_size: Any,
) -> dict[str, Any]:
    """Rebuild approved Grid geometry around the exact Market fill.

    The preflight-approved quantities, fees, minimum NET, and percentages are
    frozen.  Only price geometry and its derived risk are recalculated.
    """
    center = _decimal(average_entry, "average execution price")
    tick = _decimal(tick_size, "price tick")
    quantity = _decimal(symbol_row["quantity_per_cell"], "quantity per cell")
    initial_quantity = _decimal(symbol_row["initial_market_quantity"], "entry volume")
    maker = _decimal(symbol_row["maker_fee_rate"], "maker fee")
    taker = _decimal(symbol_row["taker_fee_rate"], "taker fee")
    target = _decimal(symbol_row["min_net_profit_usdt"], "minimum NET")
    grid_count = int(symbol_row["grid_count"])
    range_mode = str(symbol_row.get("range_mode") or "")
    range_pct_raw = symbol_row.get("requested_range_pct")
    tp_buffer = _decimal(symbol_row.get("take_profit_buffer_pct"), "Take Profit buffer")
    stop_pct_raw = symbol_row.get("stop_loss_pct")

    from .grid_position_build import gradual
    if center <= ZERO or tick <= ZERO or quantity <= ZERO or initial_quantity < ZERO or (initial_quantity == ZERO and not gradual(symbol_row)):
        raise ValueError("The actual price, price step and stored volumes must be greater than zero.")
    geometry = symbol_row.get("geometry_parameters") or {}
    if grid_count <= 0 or (not geometry and grid_count % 2):
        raise ValueError("The number of cells must be positive and even.")
    if range_mode not in {"AUTO", "MANUAL"}:
        raise ValueError("The preliminary calculation range mode has not been saved.")
    if maker < ZERO or maker >= ONE or taker < ZERO or taker >= ONE:
        raise ValueError("Saved fees must be non-negative and less than 100%.")

    half = int(geometry["buyCells"]) if geometry else grid_count // 2
    if geometry and (half < 1 or int(geometry["sellCells"]) < 1 or grid_count != half + int(geometry["sellCells"]) - int(geometry.get("tpCellIncluded", False))):
        raise ValueError("The saved BUY/SELL quantities do not match the grid levels.")
    order_notional = center * quantity
    required_fraction = (target / order_notional + taker + maker) / (ONE - maker)
    required_fraction = max(required_fraction, tick / center)
    if geometry:
        step_price = center * _decimal(geometry["stepPct"], "step %") / HUNDRED
    elif range_mode == "AUTO":
        step_price = _snap_up(center * required_fraction, tick)
    else:
        range_pct = _decimal(range_pct_raw, "manual range")
        if range_pct <= ZERO:
            raise ValueError("The positive manual precalculation range is not saved.")
        step_price = center * (range_pct / HUNDRED) / Decimal(grid_count)

    def build_prices(step: Decimal) -> list[Decimal]:
        return [
            _snap_up(center + Decimal(index - half) * step, tick)
            if index > half
            else _snap_down(center + Decimal(index - half) * step, tick)
            for index in range(grid_count + 1)
        ]

    prices = build_prices(step_price)
    cells: list[dict[str, Decimal]] = []
    for _ in range(10_001):
        cells = [
            _cell_economics(prices[index], prices[index + 1], quantity, taker, maker)
            for index in range(grid_count)
        ]
        worst = min(cells, key=lambda row: row["netUsdt"])
        if geometry or range_mode != "AUTO" or worst["netUsdt"] >= target:
            break
        step_price += tick
        prices = build_prices(step_price)
    if min(prices) <= ZERO:
        raise ValueError("BUY levels of the recalculated grid must be above zero.")
    if len(set(prices)) != len(prices):
        raise ValueError("After actual entry, adjacent grid levels coincided.")
    if not cells or min(row["netUsdt"] for row in cells) < target:
        raise ValueError("The grid from the actual entry does not provide the minimum NET stored.")

    lower = prices[0]
    upper = prices[-1]
    actual_step = min(prices[index + 1] - prices[index] for index in range(grid_count))
    from .grid_tp_policy import POLICY as TP_POLICY, target as edge_tp
    edge_policy = geometry.get("tpReferencePolicy") == TP_POLICY
    tp_reference = prices[-1] if edge_policy else None
    take_profit = edge_tp(tp_reference, tick, 1, geometry.get("takeProfitPct")) if edge_policy else _snap_up((center * (ONE + _decimal(geometry["takeProfitPct"], "TP %") / HUNDRED)
                           if geometry else upper * (ONE + tp_buffer / HUNDRED)), tick)
    if geometry and take_profit <= upper:
        raise ValueError("The overall TP must be above all initial SELL levels after entry.")
    close_floor = _snap_up(
        _close_floor(max(center, prices[-2]), quantity, target, taker, maker), tick,
    )
    if close_floor > take_profit:
        raise ValueError("Take Profit below the safe exit after the actual entry.")

    stop: Decimal | None = None
    if stop_pct_raw is not None:
        stop_pct = _decimal(stop_pct_raw, "Stop Loss percentage")
        stop = _snap_down(center * (ONE - stop_pct / HUNDRED), tick)
        if stop >= lower:
            raise ValueError("Stop Loss must be below the lower border of the recalculated grid.")

    internal = {
        "gridCount": grid_count,
        "buyCells": half,
        "pricesDecimal": prices,
        "qtyPerCellDecimal": quantity,
        "initialMarketQtyDecimal": initial_quantity,
        "centerPriceDecimal": center,
        "makerFeeRateDecimal": maker,
        "takerFeeRateDecimal": taker,
        "stopLossPriceDecimal": stop,
    }
    risk = _planned_stop_risk(internal)
    return {
        "centerPrice": _text(center),
        "lowerPrice": _text(lower),
        "upperPrice": _text(upper),
        "stepPct": _text(actual_step / center * HUNDRED),
        "takeProfitPrice": _text(take_profit),
        "takeProfitReferencePrice": _text(tp_reference),
        "stopLossPrice": _text(stop),
        "plannedStopLossRiskUsdt": _text(risk),
        "prices": [_text(price) for price in prices],
    }


def _free_usdt(wallet: dict[str, Any], margin_mode: str) -> Decimal | None:
    available = _native_free_usdt(wallet, margin_mode)
    if available is None:
        return None
    from .grid_neutral_portfolio import amount
    reserve = amount(wallet.get('coinhelmStrategyReserveUsdt',wallet.get('coinhelmNeutralReserveUsdt', '0')))
    from .trading_budget import available_after_reservations
    return available_after_reservations(available,reserve)


def _native_free_usdt(wallet: dict[str, Any], margin_mode: str) -> Decimal | None:
    from .exchange.wallet_cash import usdt_availability
    fact=usdt_availability(wallet,wallet.get('exchange','BYBIT'),margin_mode)
    return Decimal(fact['availableUsdt']) if fact['availableUsdt'] is not None else None


def _calculate_symbol_full(
    config: MultiGridConfigRequest,
    symbol_row: Any,
    facts: dict[str, Any],
) -> dict[str, Any]:
    symbol = symbol_row.symbol.strip().upper()
    instrument = facts["instrument"]
    ticker = facts["ticker"]
    fee = facts["fee"]
    lot = instrument.get("lotSizeFilter") or {}
    price_filter = instrument.get("priceFilter") or {}
    leverage_filter = instrument.get("leverageFilter") or {}
    center = _decimal(ticker.get("ask1Price") or ticker.get("markPrice") or ticker.get("lastPrice"), "entry price")
    market_price = center
    delayed_price = getattr(symbol_row, "entry_price", None)
    if delayed_price is not None:
        center = delayed_price
    tick = _decimal(price_filter.get("tickSize"), "price tick")
    qty_step = _decimal(lot.get("qtyStep"), "quantity step")
    min_qty = _decimal(lot.get("minOrderQty"), "minimum quantity")
    min_notional = _decimal(lot.get("minNotionalValue"), "minimum notional")
    max_leverage = _decimal(leverage_filter.get("maxLeverage"), "maximum leverage")
    maker = _decimal(fee.get("makerFeeRate"), "maker fee")
    taker = _decimal(fee.get("takerFeeRate"), "taker fee")
    investment = config.shared_investment_usdt if config.investment_mode == "ALL" else symbol_row.investment_usdt
    geometry = request_geometry(config)
    if symbol_row.sell_strategy == 'SOURCE_PAIRS_V1':
        if geometry is None and config._pair_close_policy == 'ACTUAL_SOURCE_STEP_V1':
            raise ValueError('Specify the step and cell counts for an exact source-pair Grid.')
        if geometry is not None:
            geometry = {**geometry, 'pairClosePolicy': config._pair_close_policy, 'initialClosePolicy': config._initial_close_policy}
    half = config.buy_cells if geometry else config.grid_count // 2
    sell_cells = config.sell_cells - int(geometry["tpCellIncluded"]) if geometry else 1
    grid_count = half + sell_cells if geometry else config.grid_count
    blockers: list[str] = []
    warnings: list[str] = []
    if symbol_row.sell_strategy == "POSITION_AVERAGE":
        warnings.append("SELL is not lower than the average position with fees and a minimum NET. The price may rise above the grid level; cell calculation is an assessment of geometry, not execution frequency.")


    if delayed_price is not None:
        if center >= market_price:
            blockers.append("The price of the deferred BUY must be lower than the current purchase price.")
        if center % tick != ZERO:
            blockers.append("The entry price must exactly match the exchange price step.")
        warnings.append("First entry: BUY Limit PostOnly at a given price. Grid - after complete execution; The maker fee is not automatically zero. The calculation maintains a conservative taker reserve. The following cycles use a regular Market entry.")

    if not SYMBOL_PATTERN.fullmatch(symbol):
        blockers.append("The ticker contains invalid characters.")
    if not geometry and grid_count % 2:
        blockers.append("The number of cells must be even.")
    if investment <= ZERO:
        blockers.append("Specify the margin for the coin.")
    if config.leverage > max_leverage:
        blockers.append(f"Maximum Bybit leverage for an instrument: {_text(max_leverage)}×.")
    if maker < ZERO or maker >= ONE or taker < ZERO or taker >= ONE:
        blockers.append("Exchange fees must be non-negative and less than 100%.")

    max_notional = investment * config.leverage
    inventory_lots = max(2 * half + 1, half + config.sell_cells + 1) if geometry else grid_count + 1
    raw_lot_notional = max_notional / Decimal(inventory_lots)
    quantity = _snap_down(raw_lot_notional / center, qty_step) if center > ZERO else ZERO
    from .trading_budget import POLICY, grid_capital, paired_quantity, side_budgets
    budget_policy = config._budget_allocation_policy
    original_quantity = quantity
    if budget_policy == POLICY and 0 <= maker < ONE and 0 <= taker < ONE and min(investment, center, qty_step) > ZERO and half > 0:
        quantity = paired_quantity(investment - _decimal(facts.get("reserveFirst", {}).get("liquidationReserveUsdt", "0"), "reserve"),
            grid_capital(center * (sell_cells + 1), config.leverage, maker, taker),
            grid_capital(center * half, config.leverage, maker, taker), qty_step,
            ceiling=min(original_quantity,_decimal(facts["reserveFirst"]["quantity"],"reserve volume")) if facts.get("reserveFirst") else original_quantity)
    order_notional = quantity * center
    initial_quantity = quantity * (sell_cells + 1)
    target = config.min_net_profit_usdt
    if order_notional > ZERO and taker < ONE and maker < ONE:
        required_fraction = (target / order_notional + taker + maker) / (ONE - maker)
    else:
        required_fraction = ZERO
    required_fraction = max(required_fraction, tick / center)
    if geometry:
        step_price = center * config.step_pct / HUNDRED
    elif config.range_mode == "AUTO":
        step_price = _snap_up(center * required_fraction, tick)
    else:
        if config.range_pct is None:
            blockers.append("For a manual range, enter the full percentage.")
            step_price = ZERO
        else:
            step_price = center * (config.range_pct / HUNDRED) / Decimal(grid_count)

    def build_prices(step: Decimal) -> list[Decimal]:
        rows: list[Decimal] = []
        for index in range(grid_count + 1):
            raw = center + Decimal(index - half) * step
            rows.append(_snap_up(raw, tick) if index > half else _snap_down(raw, tick))
        return rows

    prices = build_prices(step_price) if step_price > ZERO else []
    cells: list[dict[str, Decimal]] = []
    worst: dict[str, Decimal] | None = None
    if len(prices) == grid_count + 1 and quantity > ZERO:
        for _ in range(10_001):
            cells = [
                _cell_economics(prices[index], prices[index + 1], quantity, taker, maker)
                for index in range(grid_count)
            ]
            worst = min(cells, key=lambda row: row["netUsdt"])
            if geometry or config.range_mode != "AUTO" or worst["netUsdt"] >= target:
                break
            step_price += tick
            prices = build_prices(step_price)
    if prices and min(prices) <= ZERO:
        blockers.append("BUY levels must be above zero; reduce the step or number of BUY orders.")
    if len(set(prices)) != len(prices):
        blockers.append("After rounding, adjacent grid levels coincided.")
    if budget_policy == POLICY and 0 <= maker < ONE and 0 <= taker < ONE and prices and min(prices) > ZERO and min(investment,center,qty_step) > ZERO:
        quantity = paired_quantity(investment - _decimal(facts.get("reserveFirst", {}).get("liquidationReserveUsdt", "0"), "reserve"),
            grid_capital(center * (sell_cells + 1),config.leverage,maker,taker),
            grid_capital(sum(prices[:half],ZERO),config.leverage,maker,taker),qty_step,
            ceiling=min(original_quantity,_decimal(facts["reserveFirst"]["quantity"],"reserve volume")) if facts.get("reserveFirst") else original_quantity)
        order_notional = quantity * center
        initial_quantity = quantity * (sell_cells + 1)
        cells = [_cell_economics(prices[index],prices[index+1],quantity,taker,maker) for index in range(grid_count)]
        worst = min(cells,key=lambda row:row['netUsdt']) if cells else None
    if quantity < min_qty:
        blockers.append(f"The quantity per cell is below the exchange minimum of {_text(min_qty)}.")
    if order_notional < min_notional:
        blockers.append(f"The cell notional is less than the exchange minimum {_text(min_notional)} USDT.")

    blockers.extend(instrument_blockers(instrument, leverage=config.leverage, notional=max_notional, quantity=initial_quantity, market=delayed_price is None))
    blockers.extend(instrument_blockers(instrument, leverage=config.leverage, notional=max_notional, quantity=quantity, market=False))

    if worst is not None and worst["netUsdt"] < target:
        from .grid_net_diagnostic import detail
        index = min(range(len(cells)), key=lambda i: cells[i]['netUsdt'])
        blockers.append(detail(quantity=quantity,low=prices[index],high=prices[index+1],center=center,
            tick=tick,minimum=target,low_fee=taker,high_fee=maker,step=config.step_pct if config.step_pct is not None else (prices[index+1]-prices[index])/center*HUNDRED,
            config={**config.model_dump(mode='json',by_alias=True),'symbol':symbol_row.symbol},direction='LONG'))

    lower = prices[0] if prices else ZERO
    upper = prices[-1] if prices else ZERO
    actual_step = min((prices[index + 1] - prices[index] for index in range(grid_count)), default=ZERO)
    range_pct = ((upper - lower) / center * HUNDRED) if center > ZERO else ZERO
    from .grid_tp_policy import POLICY as TP_POLICY, target as edge_tp
    tp_reference = None
    tp = (_snap_up(center * (ONE + (config.take_profit_pct or Decimal("0.5")) / HUNDRED), tick) if geometry
          else _snap_up(upper * (ONE + config.take_profit_buffer_pct / HUNDRED), tick) if upper else ZERO)
    if budget_policy == POLICY and prices and min(prices)>ZERO and quantity>ZERO:
        from .grid_budget_geometry import response_layout
        from .grid_adaptive_ladder import step_size
        spacing=step_size([{'price':v} for v in prices])
        openings=[dict(target=str(prices[index]),quantity=str(quantity),response=str(prices[index+1]))
                  for index in reversed(range(half))]
        try:
            responses=response_layout('Buy',center,initial_quantity,prices[half+1:],openings,
                prices=prices,tick=tick,minimum=target,maker=maker,taker=taker,closing_strategy=symbol_row.sell_strategy,
                pair_close_policy=(geometry or {}).get("pairClosePolicy"), step_pct=config.step_pct)
            if geometry and geometry.get("tpReferencePolicy") == TP_POLICY:
                tp_reference=upper
                tp=edge_tp(tp_reference,tick,1,config.take_profit_pct)
                geometry["takeProfitReferencePrice"]=_text(tp_reference)
            if not geometry:
                tp=_snap_up(max([upper]+responses)*(ONE+config.take_profit_buffer_pct/HUNDRED),tick)
            response_layout('Buy',center,initial_quantity,prices[half+1:],openings[:1],
                prices=prices,tick=tick,minimum=target,maker=maker,taker=taker,tp=tp,closing_strategy=symbol_row.sell_strategy,
                pair_close_policy=(geometry or {}).get("pairClosePolicy"), step_pct=config.step_pct)
        except ValueError as exc:
            blockers.append('Cannot start both order ladders: '+str(exc))
    if geometry and geometry.get("tpReferencePolicy") == TP_POLICY and tp_reference is None and prices and quantity > ZERO:
        try:
            tp_reference=upper
            tp=edge_tp(tp_reference,tick,1,config.take_profit_pct)
            geometry["takeProfitReferencePrice"]=_text(tp_reference)
        except ValueError as exc:
            blockers.append(str(exc))
    if geometry and tp <= upper:
        blockers.append("The overall TP must be above all initial SELL levels.")
    initial_pair_close = None
    if (geometry or {}).get('pairClosePolicy') == 'ACTUAL_SOURCE_STEP_V1' and quantity > ZERO:
        from .grid_pair_step import quoted
        try:
            initial_pair_close = quoted(center, config.step_pct, tick, quantity, maker, taker, target, direction=1)
            if initial_pair_close >= tp:
                raise ValueError('The exact initial pair target must be below the separate TP.')
        except ValueError as exc:
            blockers.append(str(exc))
    close_floor = _snap_up(_close_floor(max(center, prices[-2] if len(prices) > 1 else center), quantity, target, taker, maker), tick) if quantity > ZERO else ZERO
    if tp and close_floor > tp:
        blockers.append(f"TP {_text(tp)} is below the safe exit price {_text(close_floor)}.")

    stop_pct = symbol_row.stop_loss_pct if config.stop_loss_mode == "PER_SYMBOL" else config.stop_loss_pct
    stop: Decimal | None = None
    if config.stop_loss_enabled:
        if stop_pct is None:
            blockers.append("For enabled Stop Loss, specify the percentage.")
        else:
            stop = _snap_down(center * (ONE - stop_pct / HUNDRED), tick)
            if stop >= lower:
                blockers.append("Stop Loss must be below the lower grid border.")
    if config.session_profit_protection_enabled and not config.stop_loss_enabled:
        blockers.append("Session profit protection is only available when Stop Loss is enabled.")

    high = _decimal(ticker.get("highPrice24h") or ZERO, "24h high")
    low = _decimal(ticker.get("lowPrice24h") or ZERO, "24h low")
    observed = ((high - low) / center * HUNDRED) if high > low > ZERO else None
    if observed is not None and range_pct > observed:
        warnings.append(
            f"The full grid width ({range_pct:.3f}%) exceeds the high–low range over the last 24 hours ({observed:.3f}%). This is a reference comparison with historical prices, not a calculation error. Width alone cannot determine how often cells complete."
        )
    funding = _decimal(ticker.get("fundingRate") or ZERO, "funding")
    if funding > ZERO:
        warnings.append("At a positive funding rate, LONG funding costs are not included in cell profit and may reduce the total result.")

    internal = {
        "gridCount": grid_count,
        "buyCells": half,
        "pricesDecimal": prices,
        "qtyPerCellDecimal": quantity,
        "initialMarketQtyDecimal": initial_quantity,
        "centerPriceDecimal": center,
        "makerFeeRateDecimal": maker,
        "takerFeeRateDecimal": taker,
        "stopLossPriceDecimal": stop,
    }
    risk = _planned_stop_risk(internal)
    worst_output = worst or {"grossUsdt": ZERO, "entryFeeUsdt": ZERO, "exitFeeUsdt": ZERO, "netUsdt": ZERO}
    return {
        "symbol": symbol,
        "sellStrategy": symbol_row.sell_strategy,
        "status": "NORMAL" if not blockers else "NOT_NORMAL",
        "normal": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "investmentUsdt": _text(investment),
        "budgetAllocation": budget_policy,
        "budgetSplit": facts.get("reserveFirst") or (side_budgets(investment) if budget_policy == POLICY and investment > ZERO else None),
        "reserveFirst": facts.get("reserveFirst"),
        "initialPositionCapitalUsdt": _text(grid_capital(center * initial_quantity,config.leverage,maker,taker)) if 0 <= maker < ONE and 0 <= taker < ONE else None,
        "openingCapitalUsdt": _text(grid_capital(quantity * sum(prices[:half],ZERO),config.leverage,maker,taker)) if prices and min(prices)>ZERO and 0 <= maker < ONE and 0 <= taker < ONE else None,
        "leverage": _text(config.leverage),
        "maxNotionalUsdt": _text(max_notional),
        "gridCount": grid_count,
        "maxCycles": config.max_cycles,
        "autoMarginEnabled": config.auto_margin_enabled,
        "automationControls": config.automation_controls.model_dump(),
        "buyStreakLimit": config.buy_streak_limit,
        "downsideProtectionEnabled": config.downside_protection_enabled,
        "downsideProfitBufferPct": _text(config.downside_profit_buffer_pct),
        "inventoryLots": inventory_lots,
        "geometryParameters": geometry,
        "pairClosePolicy": (geometry or {}).get("pairClosePolicy"),
        "initialClosePolicy": (geometry or {}).get("initialClosePolicy"),
        "initialPairClosePrice": _text(initial_pair_close) if initial_pair_close is not None else None,
        "buyCells": half,
        "sellCells": config.sell_cells if geometry else sell_cells,
        "tpCellIncluded": bool(geometry and geometry["tpCellIncluded"]),
        "requestedStepPct": _text(config.step_pct),
        "takeProfitPct": _text(config.take_profit_pct),
        "rangeMode": "MANUAL" if geometry else config.range_mode,
        "requestedRangePct": _text(config.range_pct),
        "rangePct": _text(range_pct),
        "stepPct": _text(actual_step / center * HUNDRED if center else ZERO),
        "centerPrice": _text(center),
        "lowerPrice": _text(lower),
        "upperPrice": _text(upper),
        "takeProfitPrice": _text(tp),
        "tpReferencePolicy": geometry.get("tpReferencePolicy") if geometry else None,
        "takeProfitReferencePrice": _text(tp_reference),
        "effectiveTakeProfitPct": _text(config.take_profit_pct or Decimal("0.5")) if geometry else None,
        "takeProfitBufferPct": _text(config.take_profit_buffer_pct),
        "stopLossPrice": _text(stop),
        "stopLossPct": _text(stop_pct) if config.stop_loss_enabled else None,
        "qtyPerCell": _text(quantity),
        "initialMarketQty": _text(initial_quantity),
        "entryMode": "CELL_AND_TP",
        "entryPrice": _text(delayed_price),
        "entryOrderType": "LIMIT_POST_ONLY" if delayed_price is not None else "MARKET",
        "entryFeeEstimateUsdt": _text(center * initial_quantity * (maker if delayed_price is not None else taker)),
        "initialTpReserveQty": _text(quantity),
        "maximumPositionQty": _text(initial_quantity + quantity * Decimal(half)),
        "initialSellCells": sell_cells,
        "orderNotionalUsdt": _text(order_notional),
        "minNetProfitUsdt": _text(target),
        "worstCell": {key: _text(value) for key, value in worst_output.items()},
        "makerFeeRate": _text(maker),
        "makerFeeSource": facts.get("feeSource", "BYBIT_ACCOUNT"),
        "takerFeeRate": _text(taker),
        "marketEntryFeeEstimateUsdt": _text(center * initial_quantity * taker),
        "fundingRate": _text(funding),
        "observed24hRangePct": _text(observed),
        "prices": [_text(price) for price in prices],
        "plannedStopLossRiskUsdt": _text(risk),
        "plannedStopLossExcludes": ["FUNDING", "SLIPPAGE"],
        "instrument": {
            "tickSize": _text(tick), "qtyStep": _text(qty_step),
            "minQty": _text(min_qty), "minNotional": _text(min_notional),
        },
    }


def calculate_symbol(config, symbol_row, facts):
    from .grid_position_build import apply_long
    return apply_long(_calculate_symbol_full(config, symbol_row, facts))


def wait_grid_run_lock(connection,run_id):
    """Wait behind reconciliation without replaying any financial operation."""
    try:
        connection.execute("SET LOCAL lock_timeout = '60s'")
        connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run_id),))
        connection.execute("SET LOCAL lock_timeout = DEFAULT")
    except LockNotAvailable as exc:
        raise ValueError('The grid reconciliation took more than a minute. The calculation has not been completed; try again.') from exc


def bind_demo_account_store(client, database, connection):
    """manual ExtraBUY/lifebuoy clients bind the existing account store
    (fee_evidence.bind_fee_store) only for a real BINANCE or BYBIT Demo connection row whose
    exchange equals the client's. Live and rows without an explicit mode stay unbound (exact legacy
    fee and wallet path, no extra SQL). The shared snapshot re-verifies the bound account against
    the owned run/account in the database before using it (fees: Bybit Demo policy only; cash:
    existing shared reservations on both exchanges).
    """
    exchange=connection.get('exchange')
    if (exchange in ('BINANCE','BYBIT') and connection.get('trading_mode')=='DEMO'
            and getattr(client,'exchange',None)==exchange):
        from .exchange.fee_evidence import bind_fee_store
        bind_fee_store(client,database,connection)
    return client


bind_bybit_demo_fee_store=bind_demo_account_store  # name kept for existing references


class MultiGridService:
    def lifebuoy(self, user_id, *, symbol=None, generation=None, config=None, session_id=None, action='quote'):
        from . import grid_lifebuoy as life
        from .grid_operations import require_grid_idle
        connection, base_url, key, secret = self._connection(user_id)
        database = self._grids.database
        run = self._grids.active_run(user_id, str(connection['id']))
        if not run:
            raise ValueError('There is no active session on the selected account.')
        if session_id and action=='get':
            return life.view(database,life.get(database,session_id,run['id']))
        with database.connect() as lock:
            wait_grid_run_lock(lock,run['id'])
            if not lock.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked',
                                ('extra-buy:'+str(connection['id']),)).fetchone()['locked']:
                raise ValueError('The account is already processing an additional purchase.')
            current_run=self._grids.active_run(user_id,str(connection['id']))
            if not current_run or str(current_run['id'])!=str(run['id']):
                raise ValueError('The session changed while waiting. Open a new calculation.')
            run=current_run
            if session_id:
                session=life.get(database,session_id,run['id'])
                symbol=session['symbol']
                if action=='stop':
                    return life.stop(database,session_id,run['id'])
                if action=='cancel':
                    return life.cancel(database,session_id,run['id'])
            row=self._grids.active_symbol(user_id,symbol,str(connection['id']))
            if (run['status']!='RUNNING' or not row or row['status']!='POSITION_ONLY'
                    or (generation is not None and str(row['cycle_generation'])!=str(generation))):
                raise ValueError('Lifebuoy is available only for the retained position of the current cycle.')
            def assert_live():
                account=self._profiles.exchange_connection(user_id,str(connection['id']))
                with database.connect() as c:
                    current=c.execute('SELECT status,cycle_generation FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                                      (run['id'],symbol)).fetchone()
                    pending=c.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND status IN ('PENDING','PROCESSING') LIMIT 1",(run['id'],)).fetchone()
                if (not account or (account['trading_mode']=='LIVE' and not account.get('live_trading_enabled'))
                        or not current or current['status']!='POSITION_ONLY' or pending
                        or str(current['cycle_generation'])!=str(row['cycle_generation'])):
                    raise ValueError('The trade, position or management has changed. New BUY is prohibited.')
            with adapter_type(connection['exchange'],bybit=BybitClient,binance=BinanceFuturesClient)(
                base_url=base_url,api_key=key,api_secret=secret,
                timeout_seconds=self._exchange_config.request_timeout_seconds,
                recv_window_ms=self._exchange_config.recv_window_ms) as client:
                bind_demo_account_store(client,database,connection)
                if action=='apply':
                    return life.apply(database,client,row,session_id,assert_live)
                if action!='quote':
                    raise ValueError('Unknown lifebuoy action.')
                require_grid_idle(database,user_id,str(connection['id']))
                return life.quote(database,client,row,config)

    def extra_buy(self, user_id, *, symbol=None, count=None, generation=None, batch_id=None, apply=False):
        from . import grid_extra_buy
        from .grid_operations import require_grid_idle
        connection, base_url, key, secret = self._connection(user_id)
        database=self._grids.database
        run=self._grids.active_run(user_id,str(connection['id']))
        if not run:
            raise ValueError('There is no active Grid session on the selected account.')
        if batch_id and not apply:
            return grid_extra_buy.view(grid_extra_buy.get_batch(database,batch_id,run['id']))
        with database.connect() as lock:
            # Queue behind the worker instead of requiring a lucky click between polls.
            wait_grid_run_lock(lock,run['id'])
            if not lock.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked',('extra-buy:'+str(connection['id']),)).fetchone()['locked']:
                raise ValueError('An additional BUY is already being calculated on this account.')
            current_run=self._grids.active_run(user_id,str(connection['id']))
            if not current_run or str(current_run['id'])!=str(run['id']):
                raise ValueError('The session changed while waiting. Open a new calculation.')
            run=current_run
            if batch_id:
                batch=grid_extra_buy.get_batch(database,batch_id,run['id'])
                if not apply or batch['status']!='QUOTED':
                    return grid_extra_buy.view(batch)
                symbol=batch['symbol']
            row=self._grids.active_symbol(user_id,symbol,str(connection['id']))
            if (run['status']!='RUNNING' or not row
                    or (generation is not None and str(row['cycle_generation'])!=str(generation))):
                raise ValueError('The cycle has changed. Update the grid and recalculate.')
            def assert_live():
                account=self._profiles.exchange_connection(user_id,str(connection['id']))
                if not account or (account['trading_mode']=='LIVE' and not account.get('live_trading_enabled')):
                    raise ValueError('New position exposure is blocked: Live trading is disabled.')
                with database.connect() as db:
                    current=db.execute('SELECT status,buy_paused,cycle_generation FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                                       (run['id'],row['symbol'])).fetchone()
                    pending=db.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND status IN ('PENDING','PROCESSING') LIMIT 1",(run['id'],)).fetchone()
                if (not current or current['status']!='RUNNING' or current['buy_paused'] or pending
                        or str(current['cycle_generation'])!=str(row['cycle_generation'])):
                    raise ValueError('The state or control of the grid has changed; new BUY orders have not been sent.')
            with adapter_type(connection["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(base_url=base_url,api_key=key,api_secret=secret,
                timeout_seconds=self._exchange_config.request_timeout_seconds,
                recv_window_ms=self._exchange_config.recv_window_ms) as client:
                bind_demo_account_store(client,database,connection)
                if apply:
                    return grid_extra_buy.apply(database,client,row,batch_id,assert_live=assert_live)
                require_grid_idle(database,user_id,str(connection['id']))
                return grid_extra_buy.create_quote(database,client,row,count)

    def __init__(
        self, profiles: ProfileRepository, grids: GridRepository,
        security: SecurityService, exchange_config: ExchangeRuntimeConfig,
    ) -> None:
        self._profiles = profiles
        self._grids = grids
        self._security = security
        self._exchange_config = exchange_config

    def _connection(
        self, user_id: str, exchange_connection_id: str | None = None,
    ) -> tuple[dict[str, Any], str, str, str]:
        if exchange_connection_id:
            row = self._profiles.exchange_connection(user_id, exchange_connection_id)
        else:
            selector = getattr(self._profiles, "selected_exchange_connection", None)
            row = selector(user_id, "GRID") if selector else self._profiles.exchange_connection(user_id)
        if not row:
            raise ExchangeConnectionError("Select the exchange account on the Grid tab.")
        try:
            base_url = self._exchange_config.base_url_for(row["exchange"], row["trading_mode"])
        except ConfigurationError as exc:
            raise ExchangeConnectionError(str(exc)) from exc
        key = self._security.decrypt(row["api_key_ciphertext"])
        secret = self._security.decrypt(row["api_secret_ciphertext"])
        if not key or not secret:
            raise ExchangeConnectionError("The exchange key and secret are not filled in.")
        return row, base_url, key, secret

    def config(self, user_id: str, account_id: str | None = None) -> dict[str, Any]:
        account_id = account_id or getattr(self._profiles, "selected_account_id", None)
        if account_id and not self._profiles.exchange_connection(user_id, account_id):
            raise ExchangeConnectionError("Exchange account not found.")
        row, symbols = self._grids.config(user_id, account_id) if account_id else self._grids.config(user_id)
        if not row:
            return default_config()
        return {
            "symbols": [
                {
                    "symbol": item["symbol"], "enabled": item["enabled"],
                    "sellStrategy": item.get("sell_strategy", "POSITION_AVERAGE"),
                    "investmentUsdt": _text(item["investment_usdt"]),
                    "stopLossPct": _text(item["stop_loss_pct"]),
                    "entryPrice": _text(item.get("entry_price")),
                }
                for item in symbols
            ],
            "investmentMode": row["investment_mode"],
            "sharedInvestmentUsdt": _text(row["shared_investment_usdt"]),
            "leverage": _text(row["leverage"]),
            **(row.get("geometry_parameters") or {}),
            "gridCount": row["grid_count"],
            "maxCycles": row.get("max_cycles"),
            "rangeMode": row["range_mode"], "rangePct": _text(row["range_pct"]),
            "minNetProfitUsdt": _text(row["min_net_profit_usdt"]),
            "takeProfitBufferPct": _text(row["take_profit_buffer_pct"]),
            "stopLossEnabled": row["stop_loss_enabled"], "stopLossMode": row["stop_loss_mode"],
            "stopLossPct": _text(row["stop_loss_pct"]),
            "demoMakerFeePct": _text(row["demo_maker_fee_pct"]),
            "demoTakerFeePct": _text(row["demo_taker_fee_pct"]),
            "autoMarginEnabled": row.get("auto_margin_enabled", False),
            "automationControls": row.get("automation_controls", GridAutomationSettings().model_dump()),
            "buyStreakLimit": row.get("buy_streak_limit"),
            "downsideProtectionEnabled": row.get("downside_protection_enabled", False),
            "downsideProfitBufferPct": _text(row.get("downside_profit_buffer_pct", 0)),
            "sessionProfitProtectionEnabled": row["session_profit_protection_enabled"],
            "sessionProfitActivationRiskPct": _text(row["session_profit_activation_risk_pct"]),
            "sessionProfitRetainPeakPct": _text(row["session_profit_retain_peak_pct"]),
            "sessionProfitMaxGivebackRiskPct": _text(row["session_profit_max_giveback_risk_pct"]),
            "sessionEnoughProfitUsdt": _text(row["session_enough_profit_usdt"]),
        }

    def save(self, user_id: str, config: MultiGridConfigRequest) -> dict[str, Any]:
        if config.step_pct is None and config.grid_count % 2:
            raise ValueError("The number of cells must be even.")
        normalized_symbols = []
        seen: set[str] = set()
        for item in config.symbols:
            symbol = item.symbol.strip().upper()
            if not SYMBOL_PATTERN.fullmatch(symbol) or symbol in seen:
                raise ValueError(f"Incorrect or duplicate ticker: {symbol}")
            seen.add(symbol)
            normalized_symbols.append({
                "symbol": symbol, "enabled": item.enabled,
                "sell_strategy": item.sell_strategy,
                "entry_price": item.entry_price,
                "investment_usdt": config.shared_investment_usdt if config.investment_mode == "ALL" and item.enabled else item.investment_usdt,
                "stop_loss_pct": config.stop_loss_pct if config.stop_loss_mode == "ALL" and item.enabled else item.stop_loss_pct,
            })
        values = {
            "investment_mode": config.investment_mode,
            "shared_investment_usdt": config.shared_investment_usdt,
            "leverage": config.leverage, "grid_count": config.grid_count, "max_cycles": config.max_cycles,
            "range_mode": config.range_mode, "range_pct": config.range_pct,
            "geometry_parameters": request_geometry(config),
            "min_net_profit_usdt": config.min_net_profit_usdt,
            "take_profit_buffer_pct": config.take_profit_buffer_pct,
            "stop_loss_enabled": config.stop_loss_enabled, "stop_loss_mode": config.stop_loss_mode,
            "stop_loss_pct": config.stop_loss_pct,
            "demo_maker_fee_pct": config.demo_maker_fee_pct,
            "demo_taker_fee_pct": config.demo_taker_fee_pct,
            "auto_margin_enabled": config.auto_margin_enabled,
            "automation_controls": config.automation_controls.model_dump(),
            "buy_streak_limit": config.buy_streak_limit,
            "downside_protection_enabled": config.downside_protection_enabled,
            "downside_profit_buffer_pct": config.downside_profit_buffer_pct,
            "session_profit_protection_enabled": config.session_profit_protection_enabled,
            "session_profit_activation_risk_pct": config.session_profit_activation_risk_pct,
            "session_profit_retain_peak_pct": config.session_profit_retain_peak_pct,
            "session_profit_max_giveback_risk_pct": config.session_profit_max_giveback_risk_pct,
            "session_enough_profit_usdt": config.session_enough_profit_usdt,
        }
        account_id = getattr(self._profiles, "selected_account_id", None)
        if account_id:
            if not self._profiles.exchange_connection(user_id, account_id):
                raise ValueError("Exchange account not found.")
            self._grids.save_config(user_id, values, normalized_symbols, account_id)
        else:
            self._grids.save_config(user_id, values, normalized_symbols)
        return self.config(user_id)

    def calculate(self, user_id: str, config: MultiGridConfigRequest) -> dict[str, Any]:
        return self._calculate(user_id, config)

    def calculate_new_exposure(
        self, user_id: str, config: MultiGridConfigRequest, symbols: set[str],
        *, exchange_connection_id: str | None = None,
    ) -> dict[str, Any]:
        normalized = {symbol.strip().upper() for symbol in symbols if symbol.strip()}
        if not normalized:
            raise ValueError("Specify the coin to calculate the new volume.")
        return self._calculate(
            user_id, config, target_symbols=normalized,
            exchange_connection_id=exchange_connection_id,
        )

    def _calculate(
        self, user_id: str, config: MultiGridConfigRequest,
        *, target_symbols: set[str] | None = None,
        exchange_connection_id: str | None = None,
    ) -> dict[str, Any]:
        if config.step_pct is None and config.grid_count % 2:
            raise ValueError("The number of cells must be even.")
        enabled = [
            row for row in config.symbols
            if row.enabled and (
                target_symbols is None or row.symbol.strip().upper() in target_symbols
            )
        ]
        if not enabled:
            raise ValueError(
                "The selected coin is not enabled in the Grid settings."
                if target_symbols is not None else "Select at least one coin."
            )
        connection, base_url, key, secret = self._connection(
            user_id, exchange_connection_id,
        )
        plans: list[dict[str, Any]] = []
        with adapter_type(connection["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(base_url=base_url, timeout_seconds=self._exchange_config.request_timeout_seconds) as market:
            with adapter_type(connection["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
                base_url=base_url, api_key=key, api_secret=secret,
                timeout_seconds=self._exchange_config.request_timeout_seconds,
                recv_window_ms=self._exchange_config.recv_window_ms,
            ) as private:
                watch_connection(private, getattr(self._profiles, 'database', None), connection)
                wallet = private.wallet_balance()
                neutral_symbols = set()
                database = getattr(self._grids, 'database', None)
                if database is not None:
                    from .grid_neutral_portfolio import reserved, claimed_symbols
                    neutral_symbols = claimed_symbols(database, connection['id'])
                    # other LONG coins counted by the same shared
                    # function as the check after entry and the Calculator.
                    neutral_reserve = reserved(database, connection['id'], client=private,
                                               ordinary=True)
                    wallet = {**wallet, 'coinhelmNeutralReserveUsdt': str(neutral_reserve)}
                margin_mode = account_margin_mode(private.account_info())
                for row in enabled:
                    symbol = row.symbol.strip().upper()
                    try:
                        instruments = market.instrument_info(symbol).get("list") or []
                        tickers = market.ticker(symbol).get("list") or []
                    except BybitError as exc:
                        if _is_invalid_symbol_error(exc):
                            raise ValueError(f"Ticker {symbol} not found on Bybit.") from exc
                        raise
                    if connection["exchange"] == "BINANCE":
                        # Planning stays read-only. Explicit Grid start sets and
                        # verifies Isolated on the flat symbol before exposure.
                        private.symbol_margin_mode(symbol)
                        instruments = private.instrument_info(symbol).get("list") or []
                    instrument = next((item for item in instruments if item.get("symbol") == symbol), None)
                    ticker = next((item for item in tickers if item.get("symbol") == symbol), None)
                    if not instrument or not ticker:
                        raise BybitError(f"Bybit did not return instrument {symbol} data.")
                    fee, fee_evidence = _lookup_fee(
                        private, symbol, connection["trading_mode"],
                    )
                    fee_source = (
                        f"{connection['exchange']}_EXECUTION_HISTORY"
                        if fee and fee.get("source") == "EXECUTION_HISTORY_MAX"
                        else f"{connection['exchange']}_{fee['source']}"
                        if fee and fee.get("source") in ("DEMO_CONFIRMED", "DEMO_DEFAULT")
                        else f"{connection['exchange']}_ACCOUNT"
                    )
                    if not fee:
                        raise BybitError(f"Bybit did not return {symbol} personal fees.")
                    plan = calculate_symbol(config, row, {
                        "instrument": instrument, "ticker": ticker,
                        "fee": fee, "feeSource": fee_source,
                    })
                    if plan['normal'] and plan.get('budgetAllocation')=='BALANCED_SIDES_V1':
                        from .grid_reserve_first import apply_long
                        try:
                            plan=apply_long(private,config,row,{'instrument':instrument,'ticker':ticker,'fee':fee,
                                'feeSource':fee_source},plan)
                        except (BybitError,ValueError,KeyError,TypeError,AttributeError,ArithmeticError) as exc:
                            plan['blockers'].append('Liquidation reserve not confirmed: '+str(exc))
                            plan.update(normal=False,status='NOT_NORMAL')
                        from .grid_budget_geometry import startup_projection
                        try:
                            if connection['exchange']=='BYBIT' and margin_mode!='ISOLATED_MARGIN':
                                raise ValueError('New LONG with a shared budget requires Isolated on Bybit.')
                            plan['initialEdgeProjection']=startup_projection(private,plan,instrument)
                        except (BybitError,ValueError,KeyError,TypeError,AttributeError,ArithmeticError) as exc:
                            # The edge-3% message already starts with this prefix: do not double it.
                            plan['blockers'].append(str(exc) if str(exc).startswith('Before opening a position:') else 'Before opening a position: '+str(exc))
                            plan.update(normal=False,status='NOT_NORMAL')
                    buffer = config.margin_buffer_usdt or ZERO
                    if buffer > 0:
                        # margin buffer over the grid: Demo and Live.
                        if plan.get('reserveFirst'):
                            plan['reserveFirst'] = {**plan['reserveFirst'], 'marginBufferUsdt': _text(buffer)}
                            plan['marginBufferUsdt'] = _text(buffer)
                        else:
                            plan['blockers'].append('The margin buffer over the grid works only with the liquidation reserve of a new LONG.')
                            plan.update(normal=False, status='NOT_NORMAL')
                    if plan['normal'] and plan.get('geometryParameters'):
                        from .grid_long_entry_risk import check_ladder
                        from .grid_reserve_first import startup_total
                        try:
                            if connection['exchange'] == 'BYBIT' and margin_mode != 'ISOLATED_MARGIN':
                                raise ValueError('The LONG price-drop check requires Isolated margin mode on Bybit.')
                            result = check_ladder(private, symbol, instrument, entry=plan['centerPrice'],
                                initial_quantity=plan['initialMarketQty'],
                                buy_prices=list(reversed(plan['prices'][:plan['buyCells']])),
                                cell_quantity=plan['qtyPerCell'], taker=plan['takerFeeRate'], leverage=plan['leverage'],
                                startup_reserve=startup_total(plan.get('reserveFirst')))
                            plan['longEntryRisk'] = {
                                'passes': result['passes'],
                                'estimatedCollateralUsdt': _text(result['collateralUsdt']),
                                'requiredCollateralUsdt': _text(result['requiredCollateralUsdt']),
                                'additionalCollateralUsdt': _text(result['additionalCollateralUsdt']),
                            }
                            if not result['passes']:
                                # the reason in numbers and the ways out (Demo and Live).
                                from .grid_long_suggestions import suggest, explain
                                ways = suggest(private, config, row, {'instrument': instrument, 'ticker': ticker,
                                               'fee': fee, 'feeSource': fee_source},
                                               margin_mode=margin_mode, exchange=connection['exchange'],
                                               shortfall=result['additionalCollateralUsdt'])
                                plan['longEntryRisk']['suggestions'] = ways
                                raise ValueError(result['message'] + ' ' + explain(result, ways))
                        except (BybitError, ValueError, ArithmeticError, KeyError, TypeError) as exc:
                            plan['blockers'].append(f'Price-drop check without SELL: {exc}')
                            plan.update(normal=False, status='NOT_NORMAL')
                        else:
                            plan['geometryParameters']['checkLongEntryLadder'] = True
                    if symbol in neutral_symbols:
                        plan['blockers'].append(symbol + ': The coin is occupied by a neutral grid. Choose another coin.')
                        plan['normal'] = False
                        plan['status'] = 'NOT_NORMAL'
                    plans.append(plan)
        if config.auto_margin_enabled and connection["exchange"] == "BYBIT" and margin_mode != "ISOLATED_MARGIN":
            for plan in plans:
                plan["blockers"].append("Automatic margin top-up requires Isolated mode on Bybit.")
                plan["normal"] = False
                plan["status"] = "NOT_NORMAL"
        risk = sum((_decimal(plan.get("plannedStopLossRiskUsdt") or ZERO, "risk") for plan in plans), ZERO)
        required_margin = sum(
            (config.shared_investment_usdt if config.investment_mode == "ALL" else row.investment_usdt for row in enabled),
            ZERO,
        ) + (config.margin_buffer_usdt or ZERO) * len(enabled)  # + margin buffer per coin
        available = _free_usdt(wallet, margin_mode)
        if available is None or required_margin > available:
            message = (
                "Bybit did not return fresh free USDT; launch blocked."
                if available is None else
                f"To start, you need {_text(required_margin)} USDT margin, {_text(available)} USDT is available."
            )
            for plan in plans:
                plan["blockers"].append(message)
                plan["normal"] = False
                plan["status"] = "NOT_NORMAL"
        return {
            "normal": all(plan["normal"] for plan in plans),
            "plans": plans,
            "sessionRiskUsdt": _text(risk),
            "exchangeAccountId": str(connection.get("id") or ""),
            "exchange": connection["exchange"],
            "tradingMode": connection["trading_mode"],
            "marginMode": margin_mode,
            "requiredMarginUsdt": _text(required_margin),
            "availableUsdt": _text(available),
            "nativeAvailableUsdt": _text(_native_free_usdt(wallet, margin_mode)),
            "neutralReservedUsdt": wallet.get("coinhelmNeutralReserveUsdt", "0"),
        }

    def quote_position_control(
        self, user_id: str, symbol: str, action: str, *, amount: Decimal | None = None,
        take_profit: Decimal | None = None, stop_loss: Decimal | None = None,
    ) -> dict[str, Any]:
        normalized = symbol.strip().upper()
        connection, base_url, key, secret = self._connection(user_id)
        grid_row = self._grids.active_symbol(
            user_id, normalized, str(connection.get("id")) if connection.get("id") else None,
        )
        if not grid_row:
            raise ValueError("The coin was not found in the current Grid session.")
        if action == "PROTECTION_SUGGESTION" and grid_row.get("status") != "POSITION_ONLY":
            raise ValueError("Quick TP selection is available only for a retained position.")
        maker_take_profit = None
        maker_lookup = getattr(self._grids, "active_final_take_profit", None)
        if action == "PROTECTION" and callable(maker_lookup):
            maker_take_profit = maker_lookup(
                str(grid_row["run_id"]), normalized, int(grid_row["cycle_number"]),
            )
        orderbook: dict[str, Any] | None = None
        with adapter_type(connection["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(base_url=base_url, timeout_seconds=self._exchange_config.request_timeout_seconds) as market:
            instruments = market.instrument_info(normalized).get("list") or []
            if action == "CLOSE" or (action == "PROTECTION" and grid_row.get('status')=='POSITION_ONLY'):
                orderbook = market.orderbook(normalized)
        with adapter_type(connection["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
            base_url=base_url, api_key=key, api_secret=secret,
            timeout_seconds=self._exchange_config.request_timeout_seconds,
            recv_window_ms=self._exchange_config.recv_window_ms,
        ) as private:
            positions = private.position(normalized).get("list") or []
            open_orders = (
                private.open_orders_for_symbol(normalized).get("list") or []
                if action == "PROTECTION" and maker_take_profit else []
            )
            wallet = private.wallet_balance()
            margin_mode = (
                (private.symbol_margin_mode(normalized) if connection["exchange"] == "BINANCE" else account_margin_mode(private.account_info()))
                if action == "MARGIN" else None
            )
            demo_funds = None
            if action == "MARGIN" and margin_mode == "ISOLATED_MARGIN" and connection.get("trading_mode") == "DEMO":
                # Demo only: fresh shared reservations with this open client; Live keeps _free_usdt.
                from .grid_neutral_portfolio import manual_margin_funds
                demo_funds = manual_margin_funds(
                    getattr(self._grids, "database", None), connection.get("id"), grid_row.get("run_id"),
                    normalized, _native_free_usdt(wallet, margin_mode), client=private,
                )
            fees: list[dict[str, Any]] = []
            if action != "MARGIN":
                try:
                    fees = private.fee_rate(normalized).get("list") or []
                except BybitError:
                    # Bybit Demo may reject fee-rate while position reads still
                    # work. The approved Grid cycle already persists its rate.
                    fees = []
            if action == "CLOSE":
                from .grid_close_quote import current_cycle_cash
                current_position = next((p for p in positions if p.get("symbol") == normalized
                    and _decimal(p.get("size") or ZERO, "volume") > ZERO), None)
                cash = current_cycle_cash(self._grids, private, grid_row, connection["id"], current_position)
        position = next((row for row in positions if row.get("symbol") == normalized and _decimal(row.get("size") or ZERO, "volume") > ZERO), None)
        instrument = next((row for row in instruments if row.get("symbol") == normalized), None)
        fee = next((row for row in fees if row.get("symbol") == normalized), None)
        if action == "CLOSE":
            grid_profit = cash["gross"] - cash["fees"] + cash["funding"]
            quantity = _decimal((position or {}).get("size") or ZERO, "position volume")
            average = _decimal((position or {}).get("avgPrice") or ZERO, "average price")
            fresh_fee = fee.get("takerFeeRate") if fee else None
            if fresh_fee in (None, "") and (connection["trading_mode"] != "DEMO" or grid_row.get("taker_fee_rate") in (None, "")):
                raise ValueError("The exchange has not confirmed the current taker exit fee.")
            taker = _decimal(fresh_fee if fresh_fee not in (None, "") else grid_row["taker_fee_rate"], "taker fee")
            if taker < ZERO:
                raise ValueError("The exit taker fee has not been confirmed.")
            # The book is acquired after history, not before a potentially long proof.
            with adapter_type(connection["exchange"], bybit=BybitMarketClient, binance=BinanceMarketClient)(base_url=base_url, timeout_seconds=self._exchange_config.request_timeout_seconds) as market:
                orderbook = market.orderbook(normalized)
            fee_source = f"{connection['exchange']}_ACCOUNT" if fresh_fee not in (None, "") else "GRID_PLAN"
            estimate = estimate_grid_market_close(
                quantity=quantity,
                average_price=average,
                grid_profit=grid_profit,
                taker_fee_rate=taker,
                bids=list((orderbook or {}).get("b") or []),
            )
            return {
                "symbol": normalized,
                "action": "CLOSE",
                "observedAtMs": int((orderbook or {}).get("ts") or time.time() * 1000),
                "gridProfitUsdt": _text(grid_profit),
                "realizedGrossUsdt": _text(cash["gross"]),
                "paidFeesUsdt": _text(cash["fees"]),
                "fundingUsdt": _text(cash["funding"]),
                "feeValuation": cash["valuation"],
                "accountingStatus": "CONFIRMED",
                "historyFromMs": cash["start"],
                "historyToMs": cash["end"],
                "unrealisedPnlUsdt": _text(_decimal((position or {}).get("unrealisedPnl") or ZERO, "unrealized PnL")),
                "quantity": _text(estimate["quantity"]),
                "averagePrice": _text(average),
                "exitVwap": _text(estimate["exitVwap"]) if quantity > ZERO else None,
                "positionGrossUsdt": _text(estimate["positionGrossUsdt"]),
                "estimatedEntryFeeUsdt": _text(estimate["estimatedEntryFeeUsdt"]),
                "estimatedExitFeeUsdt": _text(estimate["estimatedExitFeeUsdt"]),
                "positionNetUsdt": _text(estimate["positionNetUsdt"]),
                "totalNetUsdt": _text(estimate["totalNetUsdt"]),
                "takerFeeRate": _text(taker),
                "feeSource": fee_source,
                "estimateExcludes": ["FUTURE_FUNDING", "PRICE_MOVEMENT_AFTER_QUOTE"],
                "tradingMode": connection["trading_mode"],
            }
        if not position or not instrument:
            raise ValueError("Bybit did not return the latest facts of the open position.")
        quantity = _decimal(position.get("size"), "position volume")
        average = _decimal(position.get("avgPrice"), "average price")
        mark = _decimal(position.get("markPrice"), "Mark Price")
        liquidation = _decimal(position.get("liqPrice") or ZERO, "liquidation price")
        if action == "MARGIN":
            if margin_mode != "ISOLATED_MARGIN":
                raise ValueError("Adding margin is only allowed for a confirmed isolated position.")
            if amount is None:
                raise ValueError("Enter the amount of additional margin.")
            rounded = amount.quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
            if demo_funds is not None:
                available = demo_funds["availableUsdt"]
                if rounded <= ZERO:
                    raise ValueError("The amount exceeds fresh free USDT or has been rounded to zero.")
                from .grid_neutral_portfolio import require_manual_margin_amount
                require_manual_margin_amount(demo_funds, rounded)
            else:
                available = _free_usdt(wallet, margin_mode)
                if rounded <= ZERO or available is None or rounded > available:
                    raise ValueError("The amount exceeds fresh free USDT or has been rounded to zero.")
            # Display-only first-order shift for a fixed LONG quantity. This
            # deliberately does not claim the exchange maintenance-margin model.
            estimate = max(ZERO, liquidation - rounded / quantity) if liquidation > ZERO else None
            return {
                "symbol": normalized, "action": "MARGIN", "isolated": True,
                "exchange": connection["exchange"],
                "amountUsdt": _text(rounded), "availableUsdt": _text(available),
                "current": {"liquidationPrice": _text(liquidation), "quantity": _text(quantity), "averagePrice": _text(average)},
                "estimated": {"liquidationPrice": _text(estimate)},
                "estimateExcludes": ["MAINTENANCE_MARGIN", "RISK_TIER_CHANGES", "FUNDING", "EXCHANGE_RECALCULATION"],
                **({"nativeAvailableUsdt": _text(demo_funds["nativeAvailableUsdt"]),
                    "strategyReservedUsdt": _text(demo_funds["reservedUsdt"])} if demo_funds is not None else {}),
            }
        if action == "PROTECTION_SUGGESTION":
            tick = _decimal((instrument.get("priceFilter") or {}).get("tickSize"), "price tick")
            fresh_fee = fee.get("takerFeeRate") if fee else None
            saved_fee = grid_row.get("taker_fee_rate")
            fee_value = fresh_fee if fresh_fee not in (None, "") else saved_fee
            if fee_value in (None, ""):
                raise ValueError("The taker fee of the current Grid cycle could not be confirmed.")
            taker = _decimal(fee_value, "taker fee")
            suggestion = _kept_position_tp_suggestion(
                average=average, quantity=quantity, taker=taker, tick=tick, mark=mark,
            )
            return {
                "symbol": normalized, "action": action,
                "averagePrice": _text(average), "quantity": _text(quantity),
                "markPrice": _text(mark), "tickSize": _text(tick),
                "takerFeeRate": _text(taker),
                "feeSource": f"{connection['exchange']}_ACCOUNT" if fresh_fee not in (None, "") else "GRID_PLAN",
                "adverseFillPct": _text(KEPT_POSITION_TP_ADVERSE_FILL_PCT),
                **{key: _text(value) for key, value in suggestion.items()},
                "estimateExcludes": ["HISTORICAL_FUNDING", "FUTURE_FUNDING", "GREATER_SLIPPAGE", "GRID_REALIZED_RESULT"],
            }
        if take_profit is None and stop_loss is None:
            raise ValueError("Change TP or SL.")
        tick = _decimal((instrument.get("priceFilter") or {}).get("tickSize"), "price tick")
        current_take_profit = str(position.get("takeProfit") or "")
        current_take_profit_execution = "MARKET_TAKER" if current_take_profit else ""
        if not current_take_profit and maker_take_profit:
            maker_id = str(maker_take_profit.get("exchange_order_id") or "")
            maker_link = str(maker_take_profit.get("order_link_id") or "")
            confirmed_maker = next(
                (
                    row for row in open_orders
                    if (maker_id and str(row.get("orderId") or "") == maker_id)
                    or (maker_link and str(row.get("orderLinkId") or "") == maker_link)
                ),
                None,
            )
            if confirmed_maker:
                current_take_profit = str(confirmed_maker.get("price") or "")
                current_take_profit_execution = "LIMIT_MAKER"
        current_stop_loss = str(position.get("stopLoss") or "")
        current_tp_number = _decimal(current_take_profit or ZERO, "current TP")
        current_sl_number = _decimal(current_stop_loss or ZERO, "current SL")
        changes: dict[str, str] = {}
        if take_profit is not None:
            snapped_tp = (take_profit / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick
            if grid_row.get('status')=='POSITION_ONLY':
                from .grid_final_tp import native_target
                target=native_target(quantity,[],take_profit,instrument,orderbook)
                snapped_tp=target['price']
            if snapped_tp <= ZERO:
                raise ValueError("Take Profit must be greater than zero.")
            if snapped_tp != current_tp_number:
                if snapped_tp <= mark:
                    raise ValueError("For LONG, the new TP must be higher than the fresh Mark Price.")
                changes["takeProfit"] = str(_text(snapped_tp))
        if stop_loss is not None:
            if stop_loss < ZERO:
                raise ValueError("Stop Loss cannot be less than zero.")
            snapped_sl = (
                ZERO if stop_loss == ZERO else
                (stop_loss / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick
            )
            if snapped_sl != current_sl_number:
                if snapped_sl > ZERO and snapped_sl >= mark:
                    raise ValueError("For LONG, the new SL must be lower than the fresh Mark Price.")
                if snapped_sl == ZERO and grid_row.get("session_profit_protection_enabled"):
                    raise ValueError(
                        "First, disable profit protection for the entire Grid session: it requires Stop Loss."
                    )
                changes["stopLoss"] = str(_text(snapped_sl))
        if not changes:
            raise ValueError("TP and SL have not changed. Specify the new TP or SL level.")
        desired_take_profit = changes.get("takeProfit", current_take_profit)
        desired_stop_loss = changes.get("stopLoss", current_stop_loss)
        fresh_fee = fee.get("takerFeeRate") if fee else None
        saved_fee = grid_row.get("taker_fee_rate")
        fee_value = fresh_fee if fresh_fee not in (None, "") else saved_fee
        if fee_value in (None, ""):
            raise ValueError("The taker fee of the current Grid cycle could not be confirmed.")
        taker = _decimal(fee_value, "taker fee")
        fee_source = f"{connection['exchange']}_ACCOUNT" if fresh_fee not in (None, "") else "GRID_PLAN"
        retained_native = grid_row.get('status') == 'POSITION_ONLY' and (grid_row.get('retained_native_tp_enabled') or take_profit is not None)
        maker_value = fee.get('makerFeeRate') if fee else None
        if maker_value in (None, ''):maker_value=grid_row.get('maker_fee_rate')
        if retained_native and maker_value in (None, ''):
            raise ValueError('The maker fee for the exchange TP on the remaining quantity is unconfirmed.')
        tp_exit_fee = _decimal(maker_value,'maker fee') if retained_native else taker
        if not ZERO <= tp_exit_fee < 1:raise ValueError('The exchange TP fee has not been confirmed.')
        realised = _decimal(position.get("curRealisedPnl") or ZERO, "realized PnL")
        def estimate(exit_price: str, exit_fee=None) -> Decimal | None:
            price = _decimal(exit_price or ZERO, "exit price")
            if price <= ZERO:
                return None
            return (price - average) * quantity + realised - price * quantity * (taker if exit_fee is None else exit_fee)
        def remaining_estimate(exit_price: str) -> Decimal | None:
            price = _decimal(exit_price or ZERO, "exit price")
            if price <= ZERO:
                return None
            return (price - average) * quantity - average * quantity * taker - price * quantity * tp_exit_fee
        return {
            "symbol": normalized, "action": "PROTECTION",
            "current": {"takeProfit": current_take_profit, "takeProfitExecution": current_take_profit_execution, "stopLoss": current_stop_loss, "markPrice": _text(mark)},
            "desired": {"takeProfit": desired_take_profit, "stopLoss": desired_stop_loss},
            "takeProfitExecution": "LIMIT_MAKER" if retained_native else "MARKET_TAKER",
            "changes": changes,
            "estimated": {
                "takeProfitNetUsdt": _text(estimate(desired_take_profit,tp_exit_fee)),
                "stopLossNetUsdt": _text(estimate(desired_stop_loss)),
                "remainingPositionTakeProfitNetUsdt": _text(remaining_estimate(desired_take_profit)),
            },
            "estimateExcludes": ["FUTURE_FUNDING", "SLIPPAGE"],
            "feeSource": fee_source,
            "tradingMode": connection["trading_mode"],
        }
