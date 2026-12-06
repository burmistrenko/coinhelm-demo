from __future__ import annotations

import re

import math
import time
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from urllib.parse import urlparse
from uuid import UUID

import psycopg
from fastapi import Depends, APIRouter, HTTPException, Query, Request, Response, status

from .auth import AdminUser, CurrentUser, client_ip, public_user
from .calculator import CalculatorConflictError, CalculatorService
from .dashboard import DashboardService, ExchangeConnectionError
from .exchange.bybit import BybitError
from .exchange.binance import BinanceConnectionClient, BinanceError, validate_binance_connection
from .exchange.binance_futures import BinanceFuturesClient
from .market import MarketService
from .price_changes import PriceChangesService
from .grid_opportunity_service import GridOpportunityService
from .exchange.binance_futures import BinanceFuturesError
from .market_analysis import MarketAnalysisService, OpenAIAnalysisError
from .multi_grid import MultiGridService, wait_grid_run_lock
from .grid_market_study import GridMarketStudyRepository, GridMarketStudyService, public_study
from .grid_accounting import completed_cycle_accounting, unconfirmed_accounting, accounting_unavailable
from .grid_ledger import Scope, LedgerError
from .grid_cycle_economics import READ_ERRORS as ECONOMICS_READ_ERRORS, ordinary_cycle_economics
from .grid_closing_scope import attach_lifebuoy_closes, working_closing_order_ids
from .grid_automation import AutomationBusy, GridAutomationRequest, update_controls
from .models import (
    AiConnectionRequest,
    GridOpportunityRequest,
    CalculatorPositionCloseRequest,
    CreateUserRequest,
    DashboardOrderCancelRequest,
    ExchangeConnectionRequest,
    GridAddSymbolRequest,
    GridCyclePolicyRequest, GridStopRequest, GridKeepRequest,
    GridBuyPolicyRequest, GridDownsidePolicyRequest, GridAutoMarginPolicyRequest,
    GridPositionQuoteRequest, GridProtectionUpdateRequest, GridMarginAddRequest,
    GridSymbolActionRequest,
    GridMarketStudyRequest,
    LoginRequest,
    ModuleExchangeAccountRequest,
    PasswordChangeRequest,
    PreferenceUpdateRequest,
    MarketNewsRequest,
    MarketVolatilityRequest,
    MultiGridEnvelope,
    MultiGridConfigRequest,
    TradeCalculationRequest,
    TradePlacementRequest,
    LiveTradingUpdateRequest,
    BinanceMarginUpdateRequest,
)
from .repositories import (
    CalculatorOrderRepository, GridRepository, LoginAttemptRepository, MarketAnalysisRepository,
    GridSymbolAlreadyActiveError, ProfileRepository, RefreshSessionRepository, UserRepository,
    ProtectionRequestConflict,
)
from .security import masked_secret, validate_password


from .grid_operations import grid_operations, require_grid_idle
from . import grid_margin_requests as margin_requests
from .grid_demo_settings_admission import (
    DemoSettingRefused, OWNERSHIP_TEXT as DEMO_SETTING_OWNERSHIP_TEXT, STALE_TEXT as DEMO_SETTING_STALE_TEXT,
    DOWNSIDE_STALE_TEXT as DEMO_DOWNSIDE_STALE_TEXT, BUY_STREAK_STALE_TEXT as DEMO_BUY_STREAK_STALE_TEXT,
    AUTOMATION_STALE_TEXT as DEMO_AUTOMATION_STALE_TEXT, demo_auto_margin_availability, is_demo_run, save_demo_auto_margin_policy, save_demo_downside_policy,
)
from .grid_auto_margin_policy_requests import (
    APPLIED as AUTO_MARGIN_POLICY_APPLIED, CONFLICT_TEXT as AUTO_MARGIN_POLICY_CONFLICT_TEXT, PolicyRequestConflict,
    admit_demo_auto_margin_policy, current_policy_of, find_demo_auto_margin_policy_request, policy_binding,
    policy_request_result, seal_demo_auto_margin_policy,
)
from .grid_downside_policy_requests import (
    CONFLICT_TEXT as DOWNSIDE_POLICY_CONFLICT_TEXT, admit_demo_downside_policy, current_downside_policy_of,
    downside_binding, downside_request_result, find_demo_downside_policy_request, seal_demo_downside_policy,
)
from .grid_buy_streak_policy_requests import (
    CONFLICT_TEXT as BUY_STREAK_POLICY_CONFLICT_TEXT, admit_demo_buy_streak_policy, buy_streak_binding,
    buy_streak_request_result, current_buy_streak_policy_of, find_demo_buy_streak_policy_request,
    seal_demo_buy_streak_policy,
)
from .grid_automation_policy_requests import (
    CONFLICT_TEXT as AUTOMATION_POLICY_CONFLICT_TEXT, admit_demo_automation_policy, automation_binding,
    automation_request_result, current_automation_policy_of, find_demo_automation_policy_request,
    no_account_idle_refusal as automation_no_account_idle_refusal, seal_demo_automation_policy,
)


def _require_grid_operation_idle(request: Request, user: CurrentUser):
    require_grid_idle(request.app.state.database,str(user['id']),_grid_account_id(request,str(user['id'])))


router = APIRouter(prefix="/api")


@router.get('/grid/operations')
def get_grid_operations(request: Request, user: CurrentUser):
    return {'items':grid_operations(request.app.state.database,str(user['id']))}

REFRESH_COOKIE_NAME = "coinhelm-refresh-token"


def _scoped_profiles(request: Request) -> ProfileRepository:
    profiles = ProfileRepository(request.app.state.database)
    account_id = getattr(request, "headers", {}).get("X-Exchange-Account-Id")
    if account_id:
        try:
            profiles.selected_account_id = str(UUID(account_id))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid account ID.") from exc
    return profiles


def _grid_account_id(request: Request, user_id: str) -> str | None:
    if not getattr(request, "headers", {}).get("X-Exchange-Account-Id"):
        return None
    profiles = _scoped_profiles(request)
    account_id = getattr(profiles, "selected_account_id", None)
    if account_id and not profiles.exchange_connection(user_id, account_id):
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    return account_id


def _request_active_grid(grids: GridRepository, request: Request, user_id: str) -> dict | None:
    account_id = _grid_account_id(request, user_id)
    return grids.active_run(user_id, account_id) if account_id else grids.active_run(user_id)



def _set_refresh_cookie(response: Response, token: str, request: Request) -> None:
    security = request.app.state.config.security
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        max_age=security.refresh_token_days * 24 * 60 * 60,
        httponly=True,
        secure=security.refresh_cookie_secure,
        samesite="strict",
        path="/api/auth",
    )
    response.headers["Cache-Control"] = "no-store"


def _clear_refresh_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        secure=request.app.state.config.security.refresh_cookie_secure,
        samesite="strict",
        path="/api/auth",
    )
    response.headers["Cache-Control"] = "no-store"


def _create_refresh_session(request: Request, response: Response, user: dict) -> None:
    security = request.app.state.security
    token = security.issue_refresh_token()
    RefreshSessionRepository(request.app.state.database).create(
        str(user["id"]),
        security.hash_refresh_token(token),
        int(user["auth_version"]),
        security.refresh_token_expires_at(),
    )
    _set_refresh_cookie(response, token, request)


def _json_value(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _decimal_text_total(values: list[object]) -> str:
    return format(sum((Decimal(str(value)) for value in values), Decimal("0")), "f")


def _completed_history_order_ids(rows):
    result={}
    for row in rows:
        result.setdefault(row['symbol'],set()).update(row.get('closing_order_ids') or [])
    return {symbol:sorted(ids) for symbol,ids in result.items() if ids}


def _lifebuoy_history_breakdown(source, dashboard, enrich, net_key):
    ids=sorted(set(source.get('lifebuoy_closed_order_ids') or []))
    if not ids:return None
    part=enrich([{'symbol':source['symbol'],'closing_order_ids':ids}],dashboard)[0]
    return {'closing_count':len(ids),'net_usdt':part.get(net_key),
            'gross_usdt':part.get('gross_pnl_usdt'),'fee_by_asset':part.get('fee_by_asset') or {}}


def _binance_grid_market_history(
    rows: list[dict], dashboard: dict | None,
) -> list[dict]:
    """Attach read-only Binance execution economics to exact Grid close IDs."""
    trades = {
        (trade.get("symbol"), str(trade.get("orderId"))): trade
        for trade in (dashboard or {}).get("closedTrades", [])
        if trade.get("orderId") not in (None, "")
    }
    history_status = str((dashboard or {}).get("historyStatus") or "UNAVAILABLE")
    basis = str((dashboard or {}).get("marketNetBasis") or "UNAVAILABLE")
    enriched = []
    for source in rows:
        row = dict(source)
        row['lifebuoy_result'] = _lifebuoy_history_breakdown(source,dashboard,_binance_grid_market_history,'net_pnl_market_usdt')
        expected_ids = {
            str(order_id) for order_id in (row.pop("closing_order_ids", None) or [])
            if order_id not in (None, "")
        }
        row.update({
            "gross_pnl_usdt": None,
            "fee_by_asset": {},
            "net_pnl_market_usdt": None,
            "market_net_basis": basis,
            "market_pnl_status": "NOT_APPLICABLE" if not expected_ids else history_status,
            **({"history_warning": dashboard["historyWarning"]} if (dashboard or {}).get("historyWarning") else {}),
        })
        cells_completed = (source.get("close_method") == "GRID_CELLS"
                           and source.get("final_close_pnl_usdt") is not None
                           and Decimal(str(source["final_close_pnl_usdt"])) == 0)
        if (source.get("status") in {"STOPPED", "STOPPED_BY_SL", "LIQUIDATED", "ERROR"}
                and not source.get("final_close_order_id") and not cells_completed):
            # Ordinary terminal cycles still require their exact final close.
            row["market_pnl_status"] = "INCOMPLETE"
            enriched.append(row)
            continue
        final_trade = trades.get((source.get('symbol'), str(source.get('final_close_order_id') or '')))
        if final_trade is not None:
            # Display the exact final leg separately; native fee-unconverted
            # PnL remains unknown rather than being overwritten with a mark estimate.
            row['final_close_gross_usdt'] = final_trade.get('grossPnlUsdt')
            row['final_close_fee_by_asset'] = final_trade.get('feeByAsset') or {}
            row['final_close_net_market_usdt'] = final_trade.get('netPnlMarketUsdt')
        keys = [(source.get('symbol'), order_id) for order_id in expected_ids]
        matched = [trades[key] for key in keys if key in trades]
        if not expected_ids or len(matched) != len(expected_ids):
            if expected_ids and history_status == 'READY':
                row['market_pnl_status'] = 'INCOMPLETE'
            enriched.append(row)
            continue
        gross_values = [trade.get("grossPnlUsdt") for trade in matched]
        market_net_values = [trade.get("netPnlMarketUsdt") for trade in matched]
        if any(value in (None, "") for value in gross_values):
            enriched.append(row)
            continue
        fees: dict[str, list[object]] = {}
        for trade in matched:
            for asset, amount in (trade.get("feeByAsset") or {}).items():
                fees.setdefault(str(asset), []).append(amount)
        row["gross_pnl_usdt"] = _decimal_text_total(gross_values)
        row["fee_by_asset"] = {
            asset: _decimal_text_total(amounts) for asset, amounts in sorted(fees.items())
        }
        if not any(value in (None, "") for value in market_net_values):
            row["net_pnl_market_usdt"] = _decimal_text_total(market_net_values)
            row["market_pnl_status"] = "READY"
        enriched.append(row)
    return enriched


def _neutral_archive(request, user_id, account_id, account, *, run_id=None, symbol=None):
    from .completed_economics import collect, CompletedStore
    store = CompletedStore(request.app.state.database)
    return [(source.raw, source.orders, store.apply(account_id, source))
            for source in collect(request.app.state.database, account)
            if source.kind == 'SIGNED' and (run_id is None or str(source.raw['run_id']) == str(run_id))
            and (symbol is None or source.base['symbol'] == symbol)]


def _merge_completed_grids(request, user_id, account_id, account, ordinary):
    neutral = [row for _, _, row in _neutral_archive(request, user_id, account_id, account)]
    return sorted([*ordinary, *neutral],
                  key=lambda row: row['stopped_at'].timestamp() if row.get('stopped_at') else float('-inf'),
                  reverse=True)[:100]


def _completed_grid_history(request: Request, user_id: str, account_id: str, account: dict) -> list[dict]:
    from .completed_economics import read_grid_archive
    return read_grid_archive(request.app.state.database, account)


def _grid_closed_trades_dashboard(
    request: Request, user_id: str, account_id: str, *, history_symbols: list[str] | None = None,
    history_order_ids: dict[str, list[str]] | None = None,
) -> dict | None:
    try:
        options = {'history_symbols': history_symbols} if history_symbols is not None else {}
        if history_order_ids is not None:
            options['history_order_ids']=history_order_ids
        return _dashboard_service(request).load_section(
            user_id, account_id, "closed-trades", **options,
        )
    except (BybitError, ExchangeConnectionError):
        # Completed lifecycle facts remain available even while read-only
        # exchange history or an optional conversion price is unavailable.
        return None


def _binance_working_grid_market_history(
    state: dict | None, dashboard: dict | None,
) -> list[dict]:
    """Return display economics for exact filled cells in active Binance cycles."""
    result = []
    for symbol in (state or {}).get("symbols", []):
        closing_ids = working_closing_order_ids(symbol)
        identity = {
            "run_id": symbol.get("run_id"),
            "symbol": symbol.get("symbol"),
            "cycle_number": symbol.get("cycle_number"),
            "closed_order_ids": closing_ids,
            **({"lifebuoy_closed_order_ids": symbol["lifebuoy_closed_order_ids"]} if symbol.get("lifebuoy_closed_order_ids") else {}),
        }
        if not closing_ids:
            result.append({
                **identity, "gross_pnl_usdt": "0", "fee_by_asset": {},
                "net_pnl_market_usdt": "0", "market_pnl_status": "READY",
                "market_net_basis": "NO_CLOSED_CELLS",
            })
            continue
        enriched = _binance_grid_market_history(
            [{**identity, "closing_order_ids": closing_ids}], dashboard,
        )[0]
        result.append(enriched)
    return result


def _bybit_grid_exact_history(
    rows: list[dict], dashboard: dict | None, *, empty_cells_are_zero: bool = False,
) -> list[dict]:
    """Attach exact Bybit closed-PnL and fee facts to Grid close IDs."""
    trades = {
        str(trade.get("orderId")): trade
        for trade in (dashboard or {}).get("closedTrades", [])
        if trade.get("orderId") not in (None, "")
    }
    history_status = str((dashboard or {}).get("historyStatus") or (
        "READY" if dashboard is not None else "UNAVAILABLE"
    ))
    enriched = []
    for source in rows:
        row = dict(source)
        row['lifebuoy_result'] = _lifebuoy_history_breakdown(source,dashboard,_bybit_grid_exact_history,'net_pnl_usdt')
        expected_ids = {
            str(order_id) for order_id in (row.pop("closing_order_ids", None) or [])
            if order_id not in (None, "")
        }
        row.update({
            "gross_pnl_usdt": None,
            "fee_by_asset": {},
            "net_pnl_usdt": None,
            "pnl_breakdown_status": "NOT_APPLICABLE" if not expected_ids else history_status,
            "pnl_breakdown_basis": "BYBIT_CLOSED_PNL_EXACT_FEES",
            **({"history_warning": dashboard["historyWarning"]} if (dashboard or {}).get("historyWarning") else {}),
        })
        if not expected_ids and empty_cells_are_zero:
            row.update({
                "gross_pnl_usdt": "0", "fee_by_asset": {"USDT": "0"},
                "net_pnl_usdt": "0", "pnl_breakdown_status": "READY",
            })
            enriched.append(row)
            continue
        if not expected_ids:
            enriched.append(row)
            continue
        cells_completed = (source.get("close_method") == "GRID_CELLS"
                           and source.get("final_close_pnl_usdt") is not None
                           and Decimal(str(source["final_close_pnl_usdt"])) == 0)
        if (source.get("status") in {"STOPPED", "STOPPED_BY_SL", "LIQUIDATED", "ERROR"}
                and not source.get("final_close_order_id") and not cells_completed):
            # Known cell closes alone do not prove the result of the whole cycle.
            row["pnl_breakdown_status"] = "INCOMPLETE"
            enriched.append(row)
            continue
        matched = [trades[order_id] for order_id in expected_ids if order_id in trades]
        if len(matched) != len(expected_ids) or any(
            trade.get(field) in (None, "")
            for trade in matched
            for field in ("closedPnl", "openFee", "closeFee")
        ):
            if history_status == "READY":
                row["pnl_breakdown_status"] = "INCOMPLETE"
            enriched.append(row)
            continue
        net = sum((Decimal(str(trade["closedPnl"])) for trade in matched), Decimal("0"))
        commission = sum((
            Decimal(str(trade["openFee"])) + Decimal(str(trade["closeFee"]))
            for trade in matched
        ), Decimal("0"))
        row.update({
            "gross_pnl_usdt": format(net + commission, "f"),
            "fee_by_asset": {"USDT": format(commission, "f")},
            "net_pnl_usdt": format(net, "f"),
            "pnl_breakdown_status": "READY",
        })
        enriched.append(row)
    return enriched


def _bybit_working_grid_exact_history(
    state: dict | None, dashboard: dict | None,
) -> list[dict]:
    """Return exact Bybit economics for filled cells in active Grid cycles."""
    result = []
    for symbol in (state or {}).get("symbols", []):
        closing_ids = working_closing_order_ids(symbol)
        identity = {
            "run_id": symbol.get("run_id"),
            "symbol": symbol.get("symbol"),
            "cycle_number": symbol.get("cycle_number"),
            "closed_order_ids": closing_ids,
            **({"lifebuoy_closed_order_ids": symbol["lifebuoy_closed_order_ids"]} if symbol.get("lifebuoy_closed_order_ids") else {}),
        }
        result.append(_bybit_grid_exact_history(
            [{**identity, "closing_order_ids": closing_ids}], dashboard, empty_cells_are_zero=True,
        )[0])
    return result


def _grid_view(grids: GridRepository, run: dict | None) -> dict | None:
    if not run:
        return None
    run_row, symbol_rows, orders = grids.run_view(str(run["id"]))
    current_cycles = {row["symbol"]: row["cycle_number"] for row in symbol_rows}
    by_symbol: dict[str, list[dict]] = {}
    work_started: dict[str, datetime] = {}
    for order in orders:
        if order["cycle_number"] != current_cycles.get(order["symbol"]):
            continue
        if order.get("role") == "ENTRY" and order.get("created_at"):
            symbol = order["symbol"]
            created = order["created_at"]
            if symbol not in work_started or created < work_started[symbol]:
                work_started[symbol] = created
        by_symbol.setdefault(order["symbol"], []).append(_json_value(order))
    symbols = []
    for row in symbol_rows:
        item = _json_value(row)
        item["orders"] = by_symbol.get(row["symbol"], [])
        item["work_started_at"] = _json_value(work_started.get(row["symbol"]))
        symbols.append(item)
    return {"run": _json_value(run_row), "symbols": symbols}


def _binance_margin_additions(request: Request, account: dict, state: dict | None) -> dict | None:
    """Attach exact cycle additions without making Grid state depend on Binance history."""
    if not state or str(account.get("exchange")) != "BINANCE":
        return state
    exchange = request.app.state.config.exchange
    security = request.app.state.security
    with BinanceFuturesClient(
        base_url=exchange.base_url_for("BINANCE", str(account["trading_mode"])),
        api_key=security.decrypt(account["api_key_ciphertext"]),
        api_secret=security.decrypt(account["api_secret_ciphertext"]),
        timeout_seconds=exchange.request_timeout_seconds,
        recv_window_ms=exchange.recv_window_ms,
    ) as client:
        client._dashboard_poll = True
        for item in state.get("symbols", []):
            item["coinhelm_margin_added_usdt"] = item.get("manual_margin_added_usdt", 0)
            try:
                started_at = item.get("started_at")
                if isinstance(started_at, str):
                    started_at = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
                if not isinstance(started_at, datetime):
                    raise ValueError("missing cycle start")
                facts = client.position_margin_additions(
                    str(item["symbol"]), int(started_at.timestamp() * 1000),
                )
                exchange_total = Decimal(facts["amount"])
                coinhelm_total = Decimal(str(item["coinhelm_margin_added_usdt"] or 0))
                allocation = item.get("budget_margin_allocation") or {}
                if allocation.get("status") in {"SUBMITTING", "UNCERTAIN", "REJECTED"}:
                    raise ValueError("Automatic margin transfer requires reconciliation; direct additions are not confirmed.")
                budget_total = (Decimal(str(allocation["amount_usdt"]))
                                if allocation.get("status") in {"CONFIRMED", "NOT_REQUIRED"} else Decimal("0"))
                if item.get("auto_margin_unconfirmed"):
                    raise ValueError("Automatic margin top-up requires reconciliation; direct additions are not confirmed.")
                auto_total = Decimal(str(item.get("auto_margin_added_usdt") or 0))
                if item.get("feature_margin_unconfirmed"):
                    raise ValueError("Margin for Extra BUY or a SELL cell requires reconciliation; direct margin additions are unconfirmed.")
                extra_buy_total = Decimal(str(item.get("extra_buy_margin_added_usdt") or 0))
                reseed_total = Decimal(str(item.get("reseed_margin_added_usdt") or 0))
                restored_total = Decimal(str(item.get("restoration_margin_added_usdt") or 0))
                external_total = exchange_total - coinhelm_total - budget_total - auto_total - extra_buy_total - reseed_total - restored_total
                if external_total < 0:
                    raise ValueError("exchange total is below confirmed CoinHelm commands")
                item["exchange_margin_added_usdt"] = str(exchange_total)
                item["external_margin_added_usdt"] = str(external_total)
                item["margin_additions_confirmed"] = True
                item["margin_additions_error"] = None
            except (BybitError, ArithmeticError, ValueError, TypeError, KeyError) as exc:
                item["exchange_margin_added_usdt"] = None
                item["external_margin_added_usdt"] = None
                item["margin_additions_confirmed"] = False
                item["margin_additions_error"] = str(exc)
    return state


def _valid_http_url(value: str) -> bool:
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _exchange_account_view(row: dict, security) -> dict:
    key = security.decrypt(row["api_key_ciphertext"])
    secret = security.decrypt(row["api_secret_ciphertext"])
    return {
        "id": str(row["id"]), "title": row["title"],
        "theme": row.get("theme") or "crypto-man",
        "configured": bool(key and secret), "exchange": row["exchange"],
        "tradingModulesAvailable": row["exchange"] in {"BYBIT", "BINANCE"},
        "accountType": "USDT_M_FUTURES" if row["exchange"] == "BINANCE" else "UNIFIED",
        "tradingMode": row["trading_mode"],
        "liveTradingEnabled": bool(row.get("live_trading_enabled", False)),
        "marginMode": row.get("margin_mode"),
        "apiKeyMasked": masked_secret(key), "apiSecretMasked": masked_secret(secret),
        "verifiedAt": row["verified_at"].isoformat() if row["verified_at"] else None,
        "verificationStatus": row["verification_status"],
    }


def _validate_bybit_key_info(info: dict, trading_mode: str) -> None:
    if int(info.get("uta") or 0) != 1:
        raise ValueError("a Unified Trading Account API key is required")
    if int(info.get("readOnly") or 0) != 0:
        raise ValueError("the key should be Read-Write, not Read-Only")
    permissions = info.get("permissions") or {}
    contract_permissions = set(permissions.get("ContractTrade") or [])
    missing = {"Order", "Position"} - contract_permissions
    if missing:
        labels = ", ".join(sorted(missing))
        raise ValueError(f"not enough ContractTrade permissions: {labels}")
    wallet_permissions = set(permissions.get("Wallet") or [])
    if trading_mode == "LIVE" and "Withdraw" in wallet_permissions:
        raise ValueError("LIVE key must not have Wallet: Withdraw permission")


def _require_live_entry_enabled(trading_mode: str, live_trading_enabled: bool) -> None:
    if trading_mode == "LIVE" and not live_trading_enabled:
        raise HTTPException(
            status_code=409,
            detail=(
                "LIVE trading is disabled in the settings of this account. Reading and safe closing are available, but no new volume is created."
            ),
        )


def _require_no_native_protection_uncertainty(
    request: Request, user_id: str, account_id: str | None, symbols, trading_mode: str | None,
) -> None:
    """Demo only: refuse a NEW exposure on a coin of this Demo account whose earlier TP/SL
    change has an unconfirmed native outcome (shared guard, any earlier run). Read-only, before any
    native write; Live/legacy admission is unchanged (no query). The worker re-checks at entry time."""
    if str(trading_mode or '') != 'DEMO' or not account_id:
        return
    from .grid_protection_admission import NativeProtectionUncertain, require_no_native_uncertainty
    try:
        with request.app.state.database.connect() as connection:
            require_no_native_uncertainty(connection, user_id, str(account_id), list(symbols))
    except NativeProtectionUncertain as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _require_account_live_entry_enabled(
    request: Request, user_id: str, account_id: str,
) -> dict:
    account = _scoped_profiles(request).exchange_connection(
        user_id, account_id,
    )
    if not account:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    _require_live_entry_enabled(
        str(account["trading_mode"]), bool(account.get("live_trading_enabled", False)),
    )
    return account


def _verify_exchange_values(
    request: Request, exchange: str, trading_mode: str, key: str, secret: str,
) -> str | None:
    if exchange == "BINANCE":
        config = request.app.state.config.exchange
        try:
            with BinanceConnectionClient(
                base_url=config.binance_base_url_for(trading_mode),
                wallet_base_url=config.binance_wallet_base_url,
                api_key=key, api_secret=secret,
                timeout_seconds=config.request_timeout_seconds,
                recv_window_ms=config.recv_window_ms,
            ) as client:
                account = client.account()
                account_config = client.account_config()
                permissions = client.key_permissions() if trading_mode == "LIVE" else None
            validate_binance_connection(account, account_config, permissions)
            return None  # Binance margin mode is per symbol, not Bybit UTA-wide.
        except (BinanceError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=f"Binance USDT-M access not confirmed: {exc}") from exc
    try:
        base_url = request.app.state.config.exchange.base_url_for(exchange, trading_mode)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    from .exchange.bybit import BybitClient
    try:
        with BybitClient(
            base_url=base_url, api_key=key, api_secret=secret,
            timeout_seconds=request.app.state.config.exchange.request_timeout_seconds,
            recv_window_ms=request.app.state.config.exchange.recv_window_ms,
        ) as client:
            build = client.wallet_balance()
            key_info = client.api_key_info()
            account_info = client.account_info()
        from .dashboard import build_dashboard
        build_dashboard(build, {"list": []}, {"list": []}, {"list": []})
        _validate_bybit_key_info(key_info, trading_mode)
        margin_mode = str(account_info.get("marginMode") or "")
        if margin_mode not in {"ISOLATED_MARGIN", "REGULAR_MARGIN", "PORTFOLIO_MARGIN"}:
            raise ValueError("Bybit did not return supported account margin mode")
        return margin_mode
    except (BybitError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"API access not confirmed: {exc}",
        ) from exc


@router.get("/health")
def health(request: Request) -> dict:
    ready = request.app.state.database.ready()
    return {"ok": ready, "database": "ok" if ready else "unavailable"}


@router.post("/auth/login")
def login(payload: LoginRequest, request: Request, response: Response) -> dict:
    email = str(payload.email).strip().lower()
    attempts = LoginAttemptRepository(request.app.state.database)
    security_config = request.app.state.config.security
    if attempts.recent_failures(
        email,
        window_minutes=security_config.login_window_minutes,
    ) >= security_config.login_failure_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Try again later.",
        )
    users = UserRepository(request.app.state.database)
    user = users.by_email(email)
    password_ok = request.app.state.security.verify_login_password(
        user["password_hash"] if user else None,
        payload.password,
    )
    attempts.record(email, password_ok, client_ip(request))
    if not user or not password_ok:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    if request.app.state.security.password_needs_rehash(user["password_hash"]):
        users.replace_password_hash(user["id"], request.app.state.security.hash_password(payload.password))
    _create_refresh_session(request, response, user)
    return {
        "accessToken": request.app.state.security.issue_access_token(user),
        "tokenType": "bearer",
        "user": public_user(user),
    }


@router.post("/auth/refresh")
def refresh_session(request: Request, response: Response) -> dict:
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME, "")
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh session required")

    security = request.app.state.security
    sessions = RefreshSessionRepository(request.app.state.database)
    old_hash = security.hash_refresh_token(raw_token)
    session = sessions.active_for_token(old_hash)
    if not session:
        _clear_refresh_cookie(response, request)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh session expired")

    user = UserRepository(request.app.state.database).by_id(str(session["user_id"]))
    if not user or int(session["auth_version"]) != int(user["auth_version"]):
        sessions.revoke_token(old_hash)
        _clear_refresh_cookie(response, request)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh session expired")

    new_token = security.issue_refresh_token()
    rotated = sessions.rotate(
        str(session["id"]),
        old_hash,
        security.hash_refresh_token(new_token),
        security.refresh_token_expires_at(),
    )
    if not rotated:
        _clear_refresh_cookie(response, request)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh session already used")

    _set_refresh_cookie(response, new_token, request)
    return {
        "accessToken": security.issue_access_token(user),
        "tokenType": "bearer",
        "user": public_user(user),
    }


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict:
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME, "")
    if raw_token:
        RefreshSessionRepository(request.app.state.database).revoke_token(
            request.app.state.security.hash_refresh_token(raw_token),
        )
    _clear_refresh_cookie(response, request)
    return {"ok": True}


@router.post("/auth/session")
def ensure_refresh_session(request: Request, response: Response, user: CurrentUser) -> dict:
    security = request.app.state.security
    sessions = RefreshSessionRepository(request.app.state.database)
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME, "")
    if raw_token:
        token_hash = security.hash_refresh_token(raw_token)
        session = sessions.active_for_token(token_hash)
        if (
            session
            and str(session["user_id"]) == str(user["id"])
            and int(session["auth_version"]) == int(user["auth_version"])
        ):
            response.headers["Cache-Control"] = "no-store"
            return {"ok": True}
        sessions.revoke_token(token_hash)

    _create_refresh_session(request, response, user)
    return {"ok": True}


@router.get("/auth/me")
def me(user: CurrentUser) -> dict:
    return {"user": public_user(user)}


@router.post("/auth/change-password")
def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    response: Response,
    user: CurrentUser,
) -> dict:
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Password confirmation does not match")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=422, detail="New password must differ from current password")
    problems = validate_password(payload.new_password)
    if problems:
        raise HTTPException(status_code=422, detail=problems)
    if not request.app.state.security.verify_password(user["password_hash"], payload.current_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    users = UserRepository(request.app.state.database)
    users.update_password(
        str(user["id"]),
        request.app.state.security.hash_password(payload.new_password),
    )
    refreshed = users.by_id(str(user["id"]))
    RefreshSessionRepository(request.app.state.database).revoke_user(str(user["id"]))
    _create_refresh_session(request, response, refreshed)
    return {
        "ok": True,
        "accessToken": request.app.state.security.issue_access_token(refreshed),
    }


@router.get("/profile/preferences")
def get_preferences(request: Request, user: CurrentUser) -> dict:
    row = _scoped_profiles(request).preference(str(user["id"]))
    return {"theme": row["theme"] if row else "crypto-man"}


@router.put("/profile/preferences")
def update_preferences(payload: PreferenceUpdateRequest, request: Request, user: CurrentUser) -> dict:
    row = _scoped_profiles(request).update_preference(str(user["id"]), payload.theme)
    return {"theme": row["theme"]}


@router.get("/profile/connections/exchange")
def get_exchange_connection(request: Request, user: CurrentUser) -> dict:
    row = _scoped_profiles(request).exchange_connection(str(user["id"]))
    if not row:
        return {"configured": False}
    return _exchange_account_view(row, request.app.state.security)


@router.put("/profile/connections/exchange")
def save_exchange_connection(payload: ExchangeConnectionRequest, request: Request, user: CurrentUser) -> dict:
    existing = _scoped_profiles(request).exchange_connection(str(user["id"]))
    if existing:
        return update_exchange_account(str(existing["id"]), payload, request, user)
    return create_exchange_account(payload, request, user)


@router.get("/profile/exchange-accounts")
def list_exchange_accounts(request: Request, user: CurrentUser) -> dict:
    profiles = _scoped_profiles(request)
    return {
        "items": [
            _exchange_account_view(row, request.app.state.security)
            for row in profiles.exchange_connections(str(user["id"]))
        ],
        "moduleSelections": profiles.module_exchange_accounts(str(user["id"])),
    }


@router.post("/profile/exchange-accounts", status_code=status.HTTP_201_CREATED)
def create_exchange_account(
    payload: ExchangeConnectionRequest, request: Request, user: CurrentUser,
) -> dict:
    title = payload.title.strip()
    key = payload.api_key.strip()
    secret = payload.api_secret.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Enter your account name.")
    if not key or not secret:
        raise HTTPException(status_code=422, detail="API key and secret are required.")
    margin_mode = _verify_exchange_values(
        request, payload.exchange, payload.trading_mode, key, secret,
    )
    profiles = _scoped_profiles(request)
    try:
        account_id = profiles.save_exchange_connection(str(user["id"]), {
            "title": title, "exchange": payload.exchange, "trading_mode": payload.trading_mode,
            "api_key_ciphertext": request.app.state.security.encrypt(key),
            "api_secret_ciphertext": request.app.state.security.encrypt(secret),
            "margin_mode": margin_mode,
            "live_trading_enabled": False,
        })
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="There is already an account with this name.") from exc
    return _exchange_account_view(
        profiles.exchange_connection(str(user["id"]), account_id), request.app.state.security,
    )


@router.get('/profile/exchange-accounts/{account_id}/binance-preflight')
def binance_preflight_status(account_id: str, request: Request, user: CurrentUser) -> dict:
    from .binance_facts import BinanceFactsRepository
    row = _scoped_profiles(request).exchange_connection(str(user['id']),account_id)
    if not row or row['exchange'] != 'BINANCE':
        raise HTTPException(status_code=404,detail='Binance account not found.')
    facts = BinanceFactsRepository(request.app.state.database).preflight(account_id)
    if not facts or facts.get('verifiedAt') != str(row.get('verified_at')) or facts.get('tradingMode') != row['trading_mode']:
        return {'api':'NOT_CHECKED','warnings':[]}
    return facts


@router.get('/profile/exchange-accounts/{account_id}/binance-margin')
def binance_margin_status(account_id: str, request: Request, user: CurrentUser, symbols: str = '') -> dict:
    from .binance_margin import normalized_symbols
    service = _dashboard_service(request)
    try:
        row,key,secret = service._connection(str(user['id']),account_id)
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=404,detail='Binance account not found.') from exc
    if row['exchange'] != 'BINANCE':
        raise HTTPException(status_code=404,detail='Binance account not found.')
    if symbols:
        values = symbols.split(',')
    else:
        _,saved = GridRepository(request.app.state.database).config(str(user['id']),account_id)
        values = [item['symbol'] for item in saved if item.get('enabled')] or ['BTCUSDT']
    try:
        selected = normalized_symbols(values)
        if len(selected)>50:
            raise ValueError('Check no more than 50 pairs per request.')
        with service._client(row,key,secret) as client:
            if symbols:
                return {'items':[{'symbol':symbol,'marginMode':client.symbol_margin_mode(symbol)} for symbol in selected]}
            settings = client.margin_settings()
        return {**settings,'selectedSymbols':selected}
    except (BybitError,ValueError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.put('/profile/exchange-accounts/{account_id}/binance-margin')
def update_binance_margin(account_id: str, payload: BinanceMarginUpdateRequest, request: Request, user: CurrentUser) -> dict:
    from .binance_margin import update_isolated_margin
    service = _dashboard_service(request)
    try:
        row,key,secret = service._connection(str(user['id']),account_id)
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=404,detail='Binance account not found.') from exc
    if row['exchange'] != 'BINANCE':
        raise HTTPException(status_code=404,detail='Binance account not found.')
    with request.app.state.database.connect() as connection:
        managed = connection.execute('''SELECT EXISTS (
            SELECT 1 FROM grid_runs WHERE user_id=%s AND exchange_connection_id=%s
              AND status IN ('STARTING','RUNNING','STOPPING')
            ) OR EXISTS (
            SELECT 1 FROM calculator_orders WHERE user_id=%s AND exchange_connection_id=%s
              AND status IN ('SUBMITTING','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')
            ) AS active''',(str(user['id']),account_id,str(user['id']),account_id)).fetchone()
    if managed and managed['active']:
        raise HTTPException(status_code=409,detail='The Binance account has active trading. No margin mode change was submitted.')
    try:
        with service._client(row,key,secret) as client:
            result = update_isolated_margin(client,payload.symbols)
        # Only that exact preflight symbol can have its margin fact updated.
        from .binance_facts import BinanceFactsRepository
        repository = BinanceFactsRepository(request.app.state.database)
        facts = repository.preflight(account_id)
        if facts:
            confirmed = next((item for item in result['items'] if item['symbol']==facts.get('symbol') and item['status'] in ('CHANGED','ALREADY_SET')),None)
            if confirmed:
                facts['marginMode'] = confirmed['marginMode']
                facts['marginCheckedAt'] = result['asOf']
                facts['warnings'] = [warning for warning in facts.get('warnings',[]) if not warning.startswith(confirmed['symbol']+':')]
                repository.save_preflight(account_id,facts)
        return result
    except (BybitError,ValueError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/profile/exchange-accounts/{account_id}/binance-preflight')
def refresh_binance_preflight(account_id: str, request: Request, user: CurrentUser, symbol: str = 'BTCUSDT') -> dict:
    from .binance_facts import check_binance_account
    row = _scoped_profiles(request).exchange_connection(str(user['id']),account_id)
    if not row or row['exchange'] != 'BINANCE':
        raise HTTPException(status_code=404,detail='Binance account not found.')
    import re
    if not re.fullmatch(r'[A-Z0-9]{2,30}USDT',symbol):
        raise HTTPException(status_code=422,detail='Enter your Binance USDT pair.')
    return check_binance_account(request.app.state.config.exchange,request.app.state.security,
                                request.app.state.database,row,symbol=symbol)


@router.put("/profile/exchange-accounts/{account_id}")
def update_exchange_account(
    account_id: str, payload: ExchangeConnectionRequest, request: Request, user: CurrentUser,
) -> dict:
    profiles = _scoped_profiles(request)
    existing = profiles.exchange_connection(str(user["id"]), account_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    if not payload.title.strip():
        raise HTTPException(status_code=422, detail="Enter your account name.")
    grids = GridRepository(request.app.state.database)
    active_grid = grids.active_run(str(user["id"]), account_id)
    if active_grid and str(active_grid.get("exchange_connection_id") or "") == account_id:
        raise HTTPException(status_code=409, detail="First, stop the active Grid session of this account.")
    if CalculatorOrderRepository(request.app.state.database).active_for_exchange_connection(
        str(user["id"]), account_id,
    ):
        raise HTTPException(status_code=409, detail="The account has an active Calculator order.")
    key = payload.api_key.strip()
    secret = payload.api_secret.strip()
    if bool(key) != bool(secret):
        raise HTTPException(status_code=422, detail="API key and secret need to be changed together.")
    if not key and (payload.exchange != existing["exchange"] or payload.trading_mode != existing["trading_mode"]):
        raise HTTPException(status_code=422, detail="When changing the exchange or mode, enter a new pair of API key and secret.")
    if not key:
        key = request.app.state.security.decrypt(existing["api_key_ciphertext"])
        secret = request.app.state.security.decrypt(existing["api_secret_ciphertext"])
    current_margin_mode = _verify_exchange_values(
        request, payload.exchange, payload.trading_mode, key, secret,
    )
    if payload.exchange == "BINANCE" and payload.margin_mode is not None:
        raise HTTPException(status_code=422, detail="On Binance, the margin mode is set for each coin. Change from profile is not available.")
    requested_margin_mode = payload.margin_mode or current_margin_mode
    if requested_margin_mode == "PORTFOLIO_MARGIN" and requested_margin_mode != current_margin_mode:
        raise HTTPException(
            status_code=422,
            detail="CoinHelm does not include Portfolio Margin. Select Cross or Isolated.",
        )
    margin_change_requested = requested_margin_mode != current_margin_mode
    if margin_change_requested and not grids.worker_online():
        raise HTTPException(
            status_code=409,
            detail="The Grid trading command service is not running. No margin mode change was submitted.",
        )
    try:
        profiles.save_exchange_connection(str(user["id"]), {
            "title": payload.title.strip(), "exchange": payload.exchange,
            "trading_mode": payload.trading_mode,
            "api_key_ciphertext": request.app.state.security.encrypt(key),
            "api_secret_ciphertext": request.app.state.security.encrypt(secret),
            "margin_mode": current_margin_mode,
            "live_trading_enabled": (
                bool(existing.get("live_trading_enabled", False))
                if payload.trading_mode == "LIVE" and payload.exchange == existing["exchange"] and payload.trading_mode == existing["trading_mode"] else False
            ),
        }, account_id)
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="There is already an account with this name.") from exc
    response = _exchange_account_view(
        profiles.exchange_connection(str(user["id"]), account_id), request.app.state.security,
    )
    if margin_change_requested:
        try:
            response["marginModeCommandId"] = grids.enqueue(
                str(user["id"]), None, "SET_MARGIN_MODE",
                exchange_connection_id=account_id,
                margin_mode=requested_margin_mode,
            )
        except psycopg.errors.UniqueViolation as exc:
            raise HTTPException(
                status_code=409,
                detail="A margin mode change is already in progress for this account.",
            ) from exc
        response["requestedMarginMode"] = requested_margin_mode
    return response


@router.post("/profile/exchange-accounts/{account_id}/verify")
def verify_exchange_account(account_id: UUID, request: Request, user: CurrentUser) -> dict:
    profiles = _scoped_profiles(request)
    account = profiles.exchange_connection(str(user["id"]), str(account_id))
    if not account:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    security = request.app.state.security
    _verify_exchange_values(
        request, account["exchange"], account["trading_mode"],
        security.decrypt(account["api_key_ciphertext"]),
        security.decrypt(account["api_secret_ciphertext"]),
    )
    if not profiles.confirm_exchange_verification(account):
        raise HTTPException(status_code=409, detail="The connection changed during the test. Check again.")
    return {"ok": True, "status": "ok"}


@router.put("/profile/exchange-accounts/{account_id}/theme")
def update_exchange_account_theme(
    account_id: str, payload: PreferenceUpdateRequest,
    request: Request, user: CurrentUser,
) -> dict:
    row = _scoped_profiles(request).update_exchange_theme(str(user["id"]), account_id, payload.theme)
    if not row:
        raise HTTPException(status_code=404, detail="Account not found.")
    return {"theme": row["theme"]}


@router.put("/profile/exchange-accounts/{account_id}/live-trading")
def update_exchange_account_live_trading(
    account_id: str, payload: LiveTradingUpdateRequest,
    request: Request, user: CurrentUser,
) -> dict:
    profiles = _scoped_profiles(request)
    existing = profiles.exchange_connection(str(user["id"]), account_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    if str(existing["trading_mode"]) != "LIVE":
        raise HTTPException(
            status_code=422,
            detail="The LIVE switch is only available for a Live account.",
        )
    if payload.enabled and existing["exchange"] == "BINANCE":
        from .exchange.binance_futures import BinanceFuturesClient
        try:
            with BinanceFuturesClient(
                base_url=request.app.state.config.exchange.base_url_for("BINANCE", "LIVE"),
                api_key=request.app.state.security.decrypt(existing["api_key_ciphertext"]),
                api_secret=request.app.state.security.decrypt(existing["api_secret_ciphertext"]),
                timeout_seconds=request.app.state.config.exchange.request_timeout_seconds,
                recv_window_ms=request.app.state.config.exchange.recv_window_ms,
            ) as client:
                client.account_info()
        except BybitError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    updated = profiles.set_live_trading_enabled(
        str(user["id"]), account_id, payload.enabled,
    )
    if not updated:
        raise HTTPException(
            status_code=409,
            detail="First, check and save your Live Key.",
        )
    return _exchange_account_view(updated, request.app.state.security)


@router.get("/profile/exchange-accounts/commands/{command_id}")
def exchange_account_command_status(
    command_id: int, request: Request, user: CurrentUser,
) -> dict:
    command = GridRepository(request.app.state.database).command_for_user(
        str(user["id"]), command_id,
    )
    if not command or command["command"] != "SET_MARGIN_MODE":
        raise HTTPException(status_code=404, detail="Account setup command not found.")
    return {
        "commandId": int(command["id"]),
        "status": command["status"],
        "marginMode": command.get("margin_mode"),
        "error": command.get("error_text"),
    }


@router.put("/profile/module-accounts/{module}")
def select_module_exchange_account(
    module: str, payload: ModuleExchangeAccountRequest, request: Request, user: CurrentUser,
) -> dict:
    normalized = module.upper()
    if normalized not in {"GRID", "CALCULATOR"}:
        raise HTTPException(status_code=404, detail="Unknown module.")
    profiles = _scoped_profiles(request)
    active = GridRepository(request.app.state.database).active_run(str(user["id"]))
    active_account_id = str(active.get("exchange_connection_id")) if active and active.get("exchange_connection_id") else None
    if normalized == "GRID" and active_account_id and active_account_id != str(payload.account_id):
        raise HTTPException(
            status_code=409,
            detail="You cannot change your Grid account while the trading session is active.",
        )
    if normalized == "CALCULATOR" and active_account_id == str(payload.account_id):
        raise HTTPException(
            status_code=409,
            detail="This account is occupied by an active Grid session. Select another account.",
        )
    if normalized == "GRID" and CalculatorOrderRepository(
        request.app.state.database,
    ).active_for_exchange_connection(str(user["id"]), str(payload.account_id)):
        raise HTTPException(
            status_code=409,
            detail="This account has an active Calculator order. Select another account.",
        )
    try:
        profiles.select_exchange_connection(str(user["id"]), normalized, str(payload.account_id))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="This account is already selected in another module.") from exc
    return {"ok": True, "module": normalized, "accountId": str(payload.account_id)}


@router.delete("/profile/module-accounts/{module}")
def clear_module_exchange_account(module: str, request: Request, user: CurrentUser) -> dict:
    normalized = module.upper()
    if normalized not in {"GRID", "CALCULATOR"}:
        raise HTTPException(status_code=404, detail="Unknown module.")
    if normalized == "GRID" and GridRepository(request.app.state.database).active_run(str(user["id"])):
        raise HTTPException(status_code=409, detail="First stop the active Grid session.")
    _scoped_profiles(request).clear_exchange_connection_selection(
        str(user["id"]), normalized,
    )
    return {"ok": True, "module": normalized, "accountId": None}


def _dashboard_service(request: Request) -> DashboardService:
    return DashboardService(
        _scoped_profiles(request),
        request.app.state.security,
        request.app.state.config.exchange,
        GridRepository(request.app.state.database),
        CalculatorOrderRepository(request.app.state.database),
    )


def _multi_grid_service(request: Request) -> MultiGridService:
    return MultiGridService(
        _scoped_profiles(request),
        GridRepository(request.app.state.database),
        request.app.state.security,
        request.app.state.config.exchange,
    )


def _market_analysis_service(request: Request) -> MarketAnalysisService:
    return MarketAnalysisService(
        _scoped_profiles(request),
        MarketAnalysisRepository(request.app.state.database),
        request.app.state.security,
        request.app.state.config.exchange,
    )


@router.post("/profile/connections/exchange/test")
def test_exchange_connection(request: Request, user: CurrentUser) -> dict:
    try:
        return _dashboard_service(request).test_connection(str(user["id"]))
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/dashboard")
def dashboard(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
) -> dict:
    try:
        return _dashboard_service(request).load(str(user["id"]), account_id)
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        headers = {'Retry-After': str(max(1, math.ceil(exc.retry_after_seconds or 2)))} if exc.rate_limited else None
        raise HTTPException(status_code=429 if exc.rate_limited else 502, detail=str(exc), headers=headers) from exc


def _dashboard_section(
    section: str, request: Request, user: CurrentUser, account_id: str, *, day_start_ms: int | None = None,
    history_from_ms: int | None = None, history_to_ms: int | None = None,
) -> dict:
    try:
        return _dashboard_service(request).load_section(
            str(user["id"]), account_id, section, **({"day_start_ms": day_start_ms} if day_start_ms is not None else {}),
            **({"history_from_ms": history_from_ms} if history_from_ms is not None else {}),
            **({"history_to_ms": history_to_ms} if history_to_ms is not None else {}),
        )
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        headers = {'Retry-After': str(max(1, math.ceil(exc.retry_after_seconds or 2)))} if exc.rate_limited else None
        raise HTTPException(status_code=429 if exc.rate_limited else 502, detail=str(exc), headers=headers) from exc


@router.get("/dashboard/summary")
def dashboard_summary(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
) -> dict:
    return _dashboard_section("summary", request, user, account_id)


@router.get("/dashboard/positions")
def dashboard_positions(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
) -> dict:
    return _dashboard_section("positions", request, user, account_id)


@router.get("/dashboard/open-orders")
def dashboard_open_orders(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
) -> dict:
    return _dashboard_section("open-orders", request, user, account_id)


@router.get("/dashboard/closed-trades")
def dashboard_closed_trades(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
    refresh_exchange: bool = Query(default=False, alias="refreshExchange"),
    day_start_ms: int | None = Query(default=None, alias="dayStartMs", ge=0),
    history_from_ms: int | None = Query(default=None, alias="historyFromMs", ge=0),
    history_to_ms: int | None = Query(default=None, alias="historyToMs", ge=0),
) -> dict:
    if history_to_ms is not None and (history_from_ms is None or history_to_ms <= history_from_ms):
        raise HTTPException(status_code=422, detail="Incorrect history range.")
    if refresh_exchange:
        account=_scoped_profiles(request).exchange_connection(str(user['id']),account_id)
        if not account:raise HTTPException(status_code=404,detail='History account not found.')
        from .closed_trade_archive import enqueue
        enqueue(request.app.state.database,account_id,'*',int(time.time()*1000))
    return _dashboard_section("closed-trades", request, user, account_id, day_start_ms=day_start_ms,
                              history_from_ms=history_from_ms, history_to_ms=history_to_ms)


@router.post("/dashboard/orders/cancel", status_code=status.HTTP_202_ACCEPTED)
def cancel_dashboard_order(
    payload: DashboardOrderCancelRequest, request: Request, user: CurrentUser,
) -> dict:
    user_id = str(user["id"])
    account_id = str(payload.account_id)
    symbol = payload.symbol.strip().upper()
    order_id = payload.order_id.strip()
    profiles = _scoped_profiles(request)
    if not profiles.exchange_connection(user_id, account_id):
        raise HTTPException(status_code=404, detail="Exchange account not found.")

    grids = GridRepository(request.app.state.database)
    if callable(getattr(grids,'partial_closes_for_account',None)) and grids.partial_closes_for_account(user_id,account_id,{order_id}):
        raise HTTPException(status_code=409,detail='Cancel the unfilled remainder through “Close part”. The operation preserves the exact filled quantity.')
    if not grids.worker_online():
        raise HTTPException(
            status_code=409,
            detail="The trading command service is currently unavailable. Cancellation was not submitted.",
        )
    grid_rows = grids.managed_orders_for_exchange_connection(user_id, account_id)
    grid_order = next(
        (row for row in grid_rows if str(row.get("exchange_order_id") or "") == order_id),
        None,
    )
    if grid_order:
        if grid_order.get('ownership_scope')=='NEUTRAL':
            raise HTTPException(status_code=409,detail='This is a Neutral Grid cell. Stop the neutral bot in the Grid tab.')
        require_grid_idle(request.app.state.database,user_id,account_id)
        managed_symbol = str(grid_order["symbol"])
        if managed_symbol != symbol:
            raise HTTPException(status_code=409, detail="The order does not belong to the specified instrument.")
        command_id = grids.enqueue(
            user_id, str(grid_order["run_id"]), "KEEP_POSITION", symbol=managed_symbol,
        )
        return {
            "ok": True, "action": "GRID_KEEP_POSITION", "symbol": managed_symbol,
            "commandId": command_id,
            "message": "Grid for this coin will stop and all its cell orders will be canceled. The position remains open with TP/SL.",
        }
    if any(str(row.get("symbol") or "") == symbol for row in grid_rows):
        raise HTTPException(
            status_code=409,
            detail=(
                "This is an active Grid protection order. Manage TP/SL or close the position from Grid. If canceled individually, the position-management service restores the order."
            ),
        )

    calculator_rows = CalculatorOrderRepository(
        request.app.state.database,
    ).managed_orders_for_exchange_connection(user_id, account_id)
    calculator_entry = next(
        (
            row for row in calculator_rows
            if str(row.get("exchange_order_id") or "") == order_id
        ),
        None,
    )
    calculator_protection_ids = {
        str(row.get("take_profit_exchange_order_id") or "") for row in calculator_rows
    }
    calculator_symbols = {str(row.get("symbol") or "") for row in calculator_rows}
    if calculator_entry and str(calculator_entry.get("symbol") or "") != symbol:
        raise HTTPException(status_code=409, detail="The order does not belong to the specified instrument.")
    if order_id in calculator_protection_ids or (symbol in calculator_symbols and not calculator_entry):
        raise HTTPException(
            status_code=409,
            detail=(
                "This is a Calculator protection order. Manage the position through Calculator. If canceled individually, the position-management service restores the order."
            ),
        )

    command_id = grids.enqueue(
        user_id, None, "CANCEL_ORDER", symbol=symbol,
        exchange_connection_id=account_id, exchange_order_id=order_id,
        calculator_order_id=(str(calculator_entry["id"]) if calculator_entry else None),
    )
    return {
        "ok": True, "action": "CANCEL_ORDER", "symbol": symbol,
        "commandId": command_id,
        "message": "The order cancellation command has been accepted.",
    }


@router.get("/dashboard/orders/cancel/{command_id}")
def dashboard_order_cancel_status(
    command_id: int, request: Request, user: CurrentUser,
) -> dict:
    row = GridRepository(request.app.state.database).command_for_user(
        str(user["id"]), command_id,
    )
    if not row or row["command"] not in {"CANCEL_ORDER", "KEEP_POSITION"}:
        raise HTTPException(status_code=404, detail="Cancel command not found.")
    return {
        "commandId": row["id"],
        "status": row["status"],
        "error": row.get("error_text"),
        "symbol": row.get("symbol"),
        "orderId": row.get("exchange_order_id"),
    }


@router.get("/market/quote")
def market_quote(request: Request, user: CurrentUser, symbol: str = Query(min_length=3,max_length=30)) -> dict:
    try:
        return MarketService(_scoped_profiles(request),request.app.state.config.exchange).quote(str(user['id']),symbol)
    except (ValueError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        headers={'Retry-After':str(max(1,math.ceil(exc.retry_after_seconds or 2)))} if exc.rate_limited else None
        raise HTTPException(status_code=429 if exc.rate_limited else 502,detail=str(exc),headers=headers) from exc


@router.get("/market/candles")
def market_candles(
    request: Request,
    user: CurrentUser,
    symbol: str = Query(min_length=3, max_length=30),
    interval: str = Query(default="60", min_length=1, max_length=3),
    limit: int = Query(default=168, ge=1, le=1000),
) -> dict:
    try:
        return MarketService(
            _scoped_profiles(request),
            request.app.state.config.exchange,
        ).candles(str(user["id"]), symbol, interval, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        headers={'Retry-After':str(max(1,math.ceil(exc.retry_after_seconds or 2)))} if exc.rate_limited else None
        raise HTTPException(status_code=429 if exc.rate_limited else 502, detail=str(exc), headers=headers) from exc


@router.get("/market/price-changes")
def market_price_changes(
    request: Request, user: CurrentUser,
    symbol: str = Query(min_length=3, max_length=30),
    period: str = Query(default="7d", pattern="^(24h|7d|30d)$"),
) -> dict:
    try:
        return PriceChangesService(_scoped_profiles(request), request.app.state.config.exchange).calculate(str(user["id"]), symbol, period)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (BybitError, BinanceFuturesError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/market/analysis/history")
def market_analysis_history(
    request: Request,
    user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    return {"items": _market_analysis_service(request).history(str(user["id"]), limit)}


@router.get("/market/analysis/status")
def market_analysis_status(request: Request, user: CurrentUser) -> dict:
    return _market_analysis_service(request).availability(str(user["id"]))


@router.post("/market/analysis/news")
def market_analysis_news(payload: MarketNewsRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return {"item": _market_analysis_service(request).news(str(user["id"]), payload.symbols, language=request.headers.get("Accept-Language", "en"))}
    except (ValueError, ExchangeConnectionError, OpenAIAnalysisError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/market/analysis/volatility")
def market_analysis_volatility(
    payload: MarketVolatilityRequest, request: Request, user: CurrentUser,
) -> dict:
    try:
        return {"item": _market_analysis_service(request).volatility(
            str(user["id"]), payload.period, universe=payload.universe,
            min_age_days=payload.min_age_days, min_quote_volume=payload.min_quote_volume_24h,
            significant_move_threshold=payload.significant_move_threshold,
            look_ahead_hours=payload.look_ahead_hours,
            trend_efficiency_threshold=payload.trend_efficiency_threshold,
        )}
    except (ValueError, ExchangeConnectionError, OpenAIAnalysisError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _opportunity_service(request):
    return GridOpportunityService(request.app.state.database,_scoped_profiles(request),request.app.state.config)


@router.post("/market/grid-opportunities")
def start_grid_opportunities(payload: GridOpportunityRequest,request: Request,user: CurrentUser):
    try:
        if any(not s.is_finite() or s<=0 for s in payload.steps_percent): raise ValueError("Steps must be positive numbers.")
        if any(not re.fullmatch(r'[A-Z0-9]+USDT',s) for s in payload.symbols): raise ValueError("Select USDT tickers.")
        return {"item":_opportunity_service(request).start(str(user['id']),payload.symbols,payload.steps_percent,payload.end_ms)}
    except ValueError as exc: raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.get("/market/grid-opportunities")
def grid_opportunity_history(request: Request,user: CurrentUser):
    service=_opportunity_service(request)
    try:
        account=service.account(str(user['id']))
        return {"items":service.reports.history(str(user['id']),str(account['id']))}
    except ValueError as exc: raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.get("/market/grid-opportunities/{identifier}")
def grid_opportunity_report(identifier: UUID,request: Request,user: CurrentUser):
    service=_opportunity_service(request)
    try:
        account=service.account(str(user['id']))
        item=service.reports.get(str(user['id']),str(account['id']),str(identifier))
        if item is None: raise HTTPException(status_code=404,detail="No report found.")
        return {"item":item}
    except ValueError as exc: raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.get("/exchange-fees")
def exchange_fee_evidence(request: Request, user: CurrentUser,
                          symbol: str = Query(min_length=3, max_length=30)) -> dict:
    from .exchange.fee_evidence import require_fee
    symbol=symbol.strip().upper()
    if not symbol.isalnum() or not symbol.endswith('USDT'):
        raise HTTPException(status_code=422, detail="Select a linear USDT symbol.")
    service=_dashboard_service(request)
    try:
        account,key,secret=service._connection(str(user['id']))
        with service._client(account,key,secret) as client:
            fee=require_fee(client,symbol,account['trading_mode'])
        return dict(fee=fee,accountId=str(account['id']),exchange=account['exchange'],tradingMode=account['trading_mode'])
    except (ValueError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.get("/calculator/context")
def calculator_context(
    request: Request,
    user: CurrentUser,
    symbol: str = Query(min_length=3, max_length=30),
) -> dict:
    try:
        return CalculatorService(
            _scoped_profiles(request),
            request.app.state.security,
            request.app.state.config.exchange,
            orders=CalculatorOrderRepository(request.app.state.database),
            grids=GridRepository(request.app.state.database),
        ).context(str(user["id"]), symbol)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/calculator/quote")
def calculator_quote(payload: TradeCalculationRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return CalculatorService(
            _scoped_profiles(request),
            request.app.state.security,
            request.app.state.config.exchange,
            grids=GridRepository(request.app.state.database),
        ).calculate(str(user["id"]), payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/calculator/history")
def calculator_history(
    request: Request, user: CurrentUser,
    account_id: UUID = Query(alias="accountId"),
) -> dict:
    from .calculator_history import calculator_history_items, calculator_close_ids

    user_id = str(user["id"])
    account_id = str(account_id)
    account = _scoped_profiles(request).exchange_connection(user_id, account_id)
    if not account or account["exchange"] not in {"BINANCE", "BYBIT"}:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    from .completed_economics import read_calculator_archive
    return _json_value(read_calculator_archive(request.app.state.database, account))


@router.post("/calculator/orders")
def calculator_order(payload: TradePlacementRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return CalculatorService(
            _scoped_profiles(request),
            request.app.state.security,
            request.app.state.config.exchange,
            CalculatorOrderRepository(request.app.state.database),
            GridRepository(request.app.state.database),
        ).place(str(user["id"]), payload)
    except CalculatorConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/calculator/positions/{symbol}/close-quote")
def calculator_position_close_quote(
    symbol: str, request: Request, user: CurrentUser,
) -> dict:
    try:
        return CalculatorService(
            _scoped_profiles(request),
            request.app.state.security,
            request.app.state.config.exchange,
            CalculatorOrderRepository(request.app.state.database),
            GridRepository(request.app.state.database),
        ).position_close_quote(str(user["id"]), symbol)
    except CalculatorConflictError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/calculator/positions/close", status_code=status.HTTP_202_ACCEPTED)
def close_calculator_position(
    payload: CalculatorPositionCloseRequest, request: Request, user: CurrentUser,
) -> dict:
    try:
        return CalculatorService(
            _scoped_profiles(request),
            request.app.state.security,
            request.app.state.config.exchange,
            CalculatorOrderRepository(request.app.state.database),
            GridRepository(request.app.state.database),
        ).close_position(str(user["id"]), str(payload.order_id))
    except CalculatorConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


from .calculator_margin import MarginRequest as CalculatorMarginRequest


def _calculator_margin_service(request):
    return CalculatorService(_scoped_profiles(request), request.app.state.security,
        request.app.state.config.exchange, CalculatorOrderRepository(request.app.state.database),
        GridRepository(request.app.state.database))


@router.get('/calculator/positions/{order_id}/margin')
def calculator_margin_state(order_id: UUID, request: Request, user: CurrentUser):
    from .calculator_margin import state
    try:
        return state(request.app.state.database, _calculator_margin_service(request), str(user['id']), str(order_id))
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post('/calculator/positions/margin')
def add_calculator_margin(payload: CalculatorMarginRequest, request: Request, user: CurrentUser):
    from .calculator_margin import add
    try:
        return add(request.app.state.database, _calculator_margin_service(request), str(user['id']), payload)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


from .calculator_protection import COMMAND as CALCULATOR_PROTECTION_COMMAND, CalculatorProtectionRequest, queue_protection


@router.post("/calculator/positions/protection", status_code=status.HTTP_202_ACCEPTED)
def update_calculator_protection(payload: CalculatorProtectionRequest, request: Request, user: CurrentUser):
    user_id = str(user["id"])
    account = _scoped_profiles(request).selected_exchange_connection(user_id, "CALCULATOR")
    if not account or account["exchange"] not in {"BYBIT", "BINANCE"}:
        raise HTTPException(status_code=422, detail="Select the Calculator exchange account.")
    database = request.app.state.database
    if not GridRepository(database).worker_online():
        raise HTTPException(status_code=409, detail="The trading command service is unavailable.")
    try:
        command_ids = queue_protection(database, user_id, str(account["id"]), payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"commandIds": command_ids}


@router.get("/calculator/commands/{command_id}")
def calculator_command_status(
    command_id: int, request: Request, user: CurrentUser,
) -> dict:
    row = GridRepository(request.app.state.database).command_for_user(
        str(user["id"]), command_id,
    )
    if not row or row["command"] not in {"CLOSE_CALCULATOR_POSITION", CALCULATOR_PROTECTION_COMMAND}:
        raise HTTPException(status_code=404, detail="Calculator command not found.")
    if row["command"] == CALCULATOR_PROTECTION_COMMAND:
        account = _scoped_profiles(request).selected_exchange_connection(str(user["id"]), "CALCULATOR")
        if not account or str(account["id"]) != str(row.get("exchange_connection_id")):
            raise HTTPException(status_code=404, detail="Calculator command not found.")
    return {
        "commandId": row["id"], "action": row["command"],
        "status": row["status"], "error": row.get("error_text"),
        "symbol": row.get("symbol"), "orderId": str(row.get("calculator_order_id") or ""),
    }


def _attach_demo_auto_margin_availability(request: Request, user_id: str, active: dict | None, state: dict | None) -> dict | None:
    """Demo only: read-only auto-margin and downside save availability on each
    symbol row (one shared read: `demo_setting_availability`, imported under its old name).

    Plain SELECTs in one short read (no row/advisory lock, no native call, no write). Live/legacy
    runs get no new field. A database error propagates (explicit state failure, never a false
    "available"). Advisory UI fact only: the save transactions stay the authoritative guard."""
    if not active or not state:
        return state
    with request.app.state.database.connect() as connection:
        facts = demo_auto_margin_availability(connection, user_id=user_id, run_id=active['id'])
    if facts is None:
        return state
    for item in state.get('symbols', []):
        item.update(facts.get(item.get('symbol'), {
            'auto_margin_save_available': False, 'auto_margin_save_reason': DEMO_SETTING_STALE_TEXT,
            'downside_save_available': False, 'downside_save_reason': DEMO_DOWNSIDE_STALE_TEXT,
            'buy_streak_save_available': False, 'buy_streak_save_reason': DEMO_BUY_STREAK_STALE_TEXT,
            'automation_save_available': False, 'automation_save_reason': DEMO_AUTOMATION_STALE_TEXT}))
    return state


def _multi_grid_state(request: Request, user_id: str, account_id: str | None = None, *, include_margin_additions: bool = True) -> dict:
    grids = GridRepository(request.app.state.database)
    active = grids.active_run(user_id, account_id) if account_id else _request_active_grid(grids, request, user_id)
    profiles = _scoped_profiles(request)
    account = (
        profiles.exchange_connection(user_id, str(active["exchange_connection_id"]))
        if active and active.get("exchange_connection_id")
        else (profiles.exchange_connection(user_id, account_id) if account_id else profiles.selected_exchange_connection(user_id, "GRID"))
    )
    state = _grid_view(grids, active)
    state = _attach_demo_auto_margin_availability(request, user_id, active, state)
    state = _binance_margin_additions(request, account, state) if account and include_margin_additions else state
    return {
        "config": (_multi_grid_service(request).config(user_id, account_id)
                   if account_id else _multi_grid_service(request).config(user_id)),
        "running": bool(active),
        "workerOnline": grids.worker_online(),
        "liveTradingEnabled": bool(
            account
            and (
                str(account["trading_mode"]) != "LIVE"
                or account.get("live_trading_enabled", False)
            )
        ),
        "state": state,
    }


@router.get("/grid/multi/state")
def multi_grid_state(request: Request, user: CurrentUser, includeMarginAdditions: bool = True) -> dict:
    return _multi_grid_state(request, str(user["id"]), include_margin_additions=includeMarginAdditions)


def _study_account(request: Request, user_id: str) -> str:
    account = _scoped_profiles(request).selected_exchange_connection(user_id, "GRID")
    if not account:
        raise HTTPException(status_code=404, detail="Grid account not found.")
    return str(account["id"])


@router.post("/grid/multi/market-studies/calculate")
def calculate_grid_market_study(payload: GridMarketStudyRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return GridMarketStudyService(
            _multi_grid_service(request), GridMarketStudyRepository(request.app.state.database),
        ).calculate(str(user["id"]), payload)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/grid/multi/market-studies")
def grid_market_study_history(request: Request, user: CurrentUser, page: int = Query(default=1, ge=1)) -> dict:
    user_id = str(user["id"])
    account_id = _study_account(request, user_id)
    repository = GridMarketStudyRepository(request.app.state.database)
    history = repository.history(user_id, account_id, page)
    return {**history, "items": [public_study(row) for row in history["items"]]}


@router.get("/grid/multi/market-studies/{study_id}")
def grid_market_study_detail(study_id: UUID, request: Request, user: CurrentUser) -> dict:
    user_id = str(user["id"])
    row = GridMarketStudyRepository(request.app.state.database).get(user_id, _study_account(request, user_id), str(study_id))
    if not row:
        raise HTTPException(status_code=404, detail="The calculation was not found in the selected account.")
    return public_study(row)


@router.post("/grid/multi/market-studies/{study_id}/save", dependencies=[Depends(_require_grid_operation_idle)])
def save_grid_market_study(study_id: UUID, request: Request, user: CurrentUser) -> dict:
    user_id = str(user["id"])
    row = GridMarketStudyRepository(request.app.state.database).save(user_id, _study_account(request, user_id), str(study_id))
    if not row:
        raise HTTPException(status_code=404, detail="The calculation was not found in the selected account.")
    return public_study(row)


@router.get("/grid/multi/history")
def multi_grid_history(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
    include_completed: bool = Query(default=True, alias="includeCompleted"),
) -> dict:
    user_id = str(user["id"])
    account = _scoped_profiles(request).exchange_connection(user_id, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    grids = GridRepository(request.app.state.database)
    completed_rows = _completed_grid_history(request, user_id, account_id, account) if include_completed else []
    rows = []
    working_rows = []
    if str(account.get("exchange") or "").upper() == "BINANCE":
        dashboard = None
        active = grids.active_run(user_id, account_id)
        active_view = attach_lifebuoy_closes(request.app.state.database, user_id, account_id, _grid_view(grids, active))
        symbols = [row['symbol'] for row in (active_view or {}).get('symbols', [])]
        working_dashboard = dashboard
        if symbols:
            try:
                working_dashboard = _dashboard_service(request).load_section(
                    user_id, account_id, 'closed-trades', history_symbols=symbols,
                    history_order_ids={s['symbol']:working_closing_order_ids(s)
                        for s in (active_view or {}).get('symbols',[])})
            except (BybitError, ExchangeConnectionError):
                pass  # Preserve the available archive facts during a symbol-read failure.
        working_rows = _binance_working_grid_market_history(
            active_view, working_dashboard,
        )
    elif str(account.get("exchange") or "").upper() == "BYBIT":
        active = grids.active_run(user_id, account_id)
        active_view=attach_lifebuoy_closes(request.app.state.database, user_id, account_id, _grid_view(grids,active))
        required=_completed_history_order_ids(rows)
        for item in (active_view or {}).get('symbols',[]):
            required[item['symbol']]=sorted(set(required.get(item['symbol'],[])) | set(working_closing_order_ids(item)))
        dashboard = _grid_closed_trades_dashboard(request, user_id, account_id,
            **({'history_order_ids':required} if any(required.values()) else {}))
        rows = _bybit_grid_exact_history(rows, dashboard)
        working_rows = _bybit_working_grid_exact_history(
            active_view, dashboard,
        )
    if include_completed:
        rows = completed_rows
    response = {"items": [_json_value(row) for row in rows]} if include_completed else {}
    if str(account.get("exchange") or "").upper() in {"BINANCE", "BYBIT"}:
        response["workingItems"] = [_json_value(row) for row in working_rows]
    return response


@router.get('/grid/multi/economics')
def multi_grid_working_economics(request: Request, user: CurrentUser,
    account_id: str = Query(alias='accountId')) -> dict:
    """Read-only Mark reconciliation for working Long Grid cycles."""
    user_id = str(user['id'])
    account = _scoped_profiles(request).exchange_connection(user_id, account_id)
    if not account:
        raise HTTPException(status_code=404, detail='Exchange account not found.')
    exchange = str(account.get('exchange')).upper()
    if exchange not in {'BYBIT', 'BINANCE'} or str(account.get('trading_mode')).upper() not in {'DEMO', 'LIVE'}:
        return {'items': [], 'status': 'UNSUPPORTED'}
    grids = GridRepository(request.app.state.database)
    active = grids.active_run(user_id, account_id)
    view = attach_lifebuoy_closes(request.app.state.database, user_id, account_id, _grid_view(grids, active))
    items = []
    if not view:
        return {'items': items}
    service = _dashboard_service(request)
    connection, key, secret = service._connection(user_id, account_id)
    with service._client(connection, key, secret) as client:
        for cycle in view['symbols']:
            if cycle.get('status') not in {'RUNNING', 'POSITION_ONLY', 'STOPPING', 'RESTARTING'}:
                continue
            identity = {k: cycle.get(k) for k in ('run_id', 'symbol', 'cycle_number', 'cycle_generation')}
            try:
                result = ordinary_cycle_economics(Scope(exchange, account_id, str(active['id']),
                    cycle['symbol'], int(cycle['cycle_number'])), cycle, client)
                # A concurrent restart/re-add must not publish an old snapshot
                # into a newly acquired cycle, even at the same symbol price.
                fresh = _grid_view(grids, grids.active_run(user_id, account_id))
                current = next((s for s in (fresh or {}).get('symbols', [])
                    if all(s.get(k) == v for k, v in identity.items())), None)
                if current is None:
                    raise LedgerError('Cycle changed during acquisition')
                items.append({**identity, 'accounting': {
                    'status': 'READY', 'cycleGeneration': identity['cycle_generation'], **result}})
            except LedgerError as exc:
                items.append({**identity, 'accounting': {'status': 'UNCONFIRMED', 'message': str(exc)}})
            except ECONOMICS_READ_ERRORS:
                items.append({**identity, 'accounting': {
                    'status': 'UNCONFIRMED', 'message': 'Exchange history is temporarily unavailable.'}})
    return {'items': _json_value(items)}


@router.get("/grid/multi/history/{run_id}/{symbol}/{cycle_number}")
def multi_grid_cycle_report(
    run_id: UUID, symbol: str, cycle_number: int, request: Request,
    user: CurrentUser, account_id: str = Query(alias="accountId"),
) -> dict:
    user_id = str(user["id"])
    account = _scoped_profiles(request).exchange_connection(user_id, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    report = GridRepository(request.app.state.database).cycle_report(
        user_id, account_id, str(run_id), symbol.upper(), cycle_number,
    )
    if report is None:
        neutral = _neutral_archive(request, user_id, account_id, account, run_id=str(run_id), symbol=symbol.upper())
        if neutral and neutral[0][2]['cycle_number'] == cycle_number:
            from .grid_neutral_history import completed_neutral_report
            run, orders, row = neutral[0]
            return _json_value(completed_neutral_report(account, run, orders, row))
    if report is None:
        raise HTTPException(status_code=404, detail="The completed Grid was not found in the selected account.")
    cycle = report["cycle"]
    cycle["grid_profit_confirmed"] = not any(
        order["role"] == "CELL_SELL" and order.get("closed_pnl_usdt") is None
        and str(order.get("status") or "").startswith("FILLED")
        for order in report["orders"]
    )
    exchange_trades = []
    closing_ids = {
        str(order["exchange_order_id"])
        for order in report["orders"]
        if order["role"] in {"CELL_SELL", "FINAL_CLOSE"}
        and order.get("exchange_order_id")
        and str(order.get("status") or "").startswith("FILLED")
    }
    if cycle.get("final_close_order_id"):
        closing_ids.add(str(cycle["final_close_order_id"]))
    from .grid_closing_scope import observed_sell_id
    generation=(report.get('plan') or {}).get('cycle_generation')
    recovery_ids=sorted({identity for pair in report.get('lifebuoys',[])
        if generation and str(pair.get('cycle_generation'))==str(generation) and (identity:=observed_sell_id(pair))})
    closing_ids.update(recovery_ids)
    cycle['lifebuoy_closed_order_ids']=recovery_ids
    from .completed_economics import collect, CompletedStore
    saved_source = next((source for source in collect(request.app.state.database, account)
                         if source.kind == 'LONG' and source.key[1:] == (str(run_id),symbol.upper(),cycle_number)),None)
    lot_accounting = unconfirmed_accounting()
    if saved_source is not None:
        persisted = CompletedStore(request.app.state.database).apply(account_id,saved_source,details=True)
        cycle.update({key:value for key,value in persisted.items() if key not in {'started_at','stopped_at'}})
        exchange_trades = persisted.get('exchange_trades',[])
        lot_accounting = persisted.get('lot_accounting') or lot_accounting
    plan = report['plan'] or {}
    cycle['cycle_start_number'] = plan.get('cycle_start_number')
    fields = (
        "investment_usdt", "leverage", "grid_count", "center_price", "lower_price",
        "upper_price", "step_pct", "quantity_per_cell", "initial_market_quantity",
        "initial_tp_reserve_quantity", "geometry_parameters",
        "take_profit_price", "stop_loss_price", "maker_fee_rate", "taker_fee_rate",
        "min_net_profit_usdt", "planned_stop_loss_risk_usdt", "range_mode",
        "requested_range_pct", "take_profit_buffer_pct", "stop_loss_pct", "tick_size",
        "cycle_limit", "cycle_start_number", "restoration_state", "cycle_generation",
    )
    return _json_value({
        "cycle": {key: value for key, value in cycle.items()
                  if key not in {"plan_snapshot", "levels_snapshot", "current_plan"}},
        "plan": {**{key: plan.get(key) for key in fields}, "sell_strategy": cycle.get("sell_strategy")},
        "plan_available": bool(plan),
        "reportAccountId": account_id,
        "levels": report["levels"],
        "orders": report["orders"],
        "exchange_trades": exchange_trades,
        "lot_accounting": lot_accounting,
        "restorations": report.get("restorations", []),
    })


@router.get("/grid/multi")
def multi_grid(
    request: Request, user: CurrentUser,
    account_id: str = Query(alias="accountId"),
) -> dict:
    user_id = str(user["id"])
    account = _scoped_profiles(request).exchange_connection(user_id, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Exchange account not found.")
    return {
        **_multi_grid_state(request, user_id, account_id),
        "completedHistory": [
            _json_value(row)
            for row in _completed_grid_history(request, user_id, account_id, account)
        ],
    }


@router.post("/grid/multi/calculate")
def calculate_multi_grid(payload: MultiGridEnvelope, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).calculate(str(user["id"]), payload.config)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/grid/multi/save", dependencies=[Depends(_require_grid_operation_idle)])
def save_multi_grid(payload: MultiGridEnvelope, request: Request, user: CurrentUser) -> dict:
    try:
        config = _multi_grid_service(request).save(str(user["id"]), payload.config)
        return {"config": config}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/grid/multi/start", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(_require_grid_operation_idle)])
def start_multi_grid(payload: MultiGridEnvelope, request: Request, user: CurrentUser) -> dict:
    user_id = str(user["id"])
    grids = GridRepository(request.app.state.database)
    if _request_active_grid(grids, request, user_id):
        raise HTTPException(status_code=409, detail="This account already has an active Grid session.")
    if not grids.worker_online():
        raise HTTPException(
            status_code=409,
            detail="The Grid trading command service is not running. Trading session start is blocked.",
        )
    service = _multi_grid_service(request)
    try:
        quote = service.calculate(user_id, payload.config)
        if not quote["normal"]:
            raise ValueError("Launch blocked: fix calculator errors.")
        _require_account_live_entry_enabled(
            request, user_id, str(quote["exchangeAccountId"]),
        )
        _require_no_native_protection_uncertainty(  # Demo only, before the run exists
            request, user_id, str(quote["exchangeAccountId"]),
            [plan["symbol"] for plan in quote["plans"]], quote.get("tradingMode"),
        )
        service.save(user_id, payload.config)
        run_id = grids.create_run(
            user_id, quote["exchange"], quote["tradingMode"], quote["exchangeAccountId"],
            quote["plans"], quote["sessionRiskUsdt"],
        )
        return {"runId": run_id, "quote": quote, "status": "STARTING"}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="This account already has an active Grid session.") from exc


def _active_grid_or_409(request: Request, user_id: str) -> tuple[GridRepository, dict]:
    grids = GridRepository(request.app.state.database)
    run = _request_active_grid(grids, request, user_id)
    if not run:
        raise HTTPException(status_code=409, detail="There is no active Grid session.")
    return grids, run


def _demo_stop_account(request: Request, user_id: str) -> str:
    account_id = _grid_account_id(request,user_id)
    account = ProfileRepository(request.app.state.database).exchange_connection(user_id,account_id) if account_id else None
    if not account or account['trading_mode'] != 'DEMO':
        raise HTTPException(status_code=409,detail='Stop recovery is available only for the selected Demo account.')
    return account_id


def _stop_request_result(row: dict) -> dict:
    return dict(ok=True,runId=str(row['run_id']),commandId=row['id'],status=row['status'],
                error=row.get('error_text'),action='STOP_ALL',runStatus=row.get('run_status'))


@router.get('/grid/multi/stop/requests/{request_id}')
def grid_stop_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    uid=str(user['id']);aid=_demo_stop_account(request,uid)
    row=GridRepository(request.app.state.database).stop_request(uid,aid,str(request_id))
    if not row:
        raise HTTPException(status_code=404,detail='No command with this identifier has been found yet. No duplicate command was sent.')
    return _stop_request_result(row)


@router.post("/grid/multi/stop", status_code=status.HTTP_202_ACCEPTED)
def stop_multi_grid(request: Request, user: CurrentUser, payload: GridStopRequest | None = None) -> dict:
    user_id = str(user["id"])
    if payload is not None:
        account_id=_demo_stop_account(request,user_id)
        grids=GridRepository(request.app.state.database)
        targets=sorted([row.model_dump(by_alias=True,mode='json') for row in payload.targets],key=lambda row:row['symbol']) if payload.targets else None
        existing=grids.stop_request(user_id,account_id,str(payload.request_id))
        if existing:
            if str(existing['run_id']) != str(payload.run_id) or existing['stop_request_targets'] != targets:
                raise HTTPException(status_code=409,detail='The Grid session has changed. Refresh the confirmation.')
            return _stop_request_result(existing)
        if not targets:
            raise HTTPException(status_code=409,detail='Refresh the stop confirmation: generation and revision are unconfirmed.')
        with request.app.state.database.connect() as connection:
            worker=connection.execute('SELECT worker_id,stop_context_worker_id FROM grid_worker_heartbeat').fetchone()
        if not worker or worker['worker_id'] != worker['stop_context_worker_id']:
            raise HTTPException(status_code=409,detail='The worker has not confirmed generation protection yet. Confirm again after the update.')
        _require_grid_operation_idle(request,user)
        try:row=grids.enqueue_stop_request(user_id,account_id,str(payload.run_id),str(payload.request_id),targets)
        except ValueError as exc:raise HTTPException(status_code=409,detail=str(exc)) from exc
        return _stop_request_result(row)
    grids, run = _active_grid_or_409(request, user_id)
    if run.get('trading_mode')=='DEMO':
        raise HTTPException(status_code=409,detail='Refresh the page before stopping Demo: an operation ID is required.')
    # The legacy Live path keeps its existing idle check and enqueue behavior.
    _require_grid_operation_idle(request,user)
    command_id = grids.enqueue(user_id, str(run["id"]), "STOP_ALL")
    return {"ok": True, "runId": str(run["id"]), "commandId": command_id}


def _symbol_command(command: str, payload: GridSymbolActionRequest, request: Request, user: dict) -> dict:
    user_id = str(user["id"])
    grids, run = _active_grid_or_409(request, user_id)
    symbol = payload.symbol.strip().upper()
    if not grids.active_symbol(user_id, symbol, run.get('exchange_connection_id')):
        raise HTTPException(status_code=409, detail='This Grid is complete and does not control the current position of the coin.')
    command_id = grids.enqueue(user_id, str(run["id"]), command, symbol=symbol)
    return {"ok": True, "runId": str(run["id"]), "symbol": symbol, "commandId": command_id}


def _symbol_action_request_result(row: dict) -> dict:
    return dict(ok=True,runId=str(row['run_id']),commandId=row['id'],symbol=row['symbol'],
                status=row['status'],error=row.get('error_text'),action=row['command'],
                symbolStatus=row.get('symbol_status'),cycleGeneration=str(row['current_generation']) if row.get('current_generation') else None,
                cycleNumber=row.get('current_cycle_number'))


def _symbol_action_status(command: str, request_id: UUID, request: Request, user: dict) -> dict:
    uid=str(user['id']);aid=_demo_stop_account(request,uid)
    row=GridRepository(request.app.state.database).symbol_action_request(uid,aid,str(request_id),command)
    if not row:
        raise HTTPException(status_code=404,detail='The original command has not been found yet. No duplicate command was sent.')
    return _symbol_action_request_result(row)


@router.get('/grid/multi/keep/requests/{request_id}')
def grid_keep_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    return _symbol_action_status('KEEP_POSITION',request_id,request,user)


@router.get('/grid/multi/stop-symbol/requests/{request_id}')
def grid_stop_symbol_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    return _symbol_action_status('STOP_SYMBOL',request_id,request,user)


@router.get('/grid/multi/restart-symbol/requests/{request_id}')
def grid_restart_symbol_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # Read-only original-command lookup; never enqueues or opens a native client.
    return _symbol_action_status('RESTART_SYMBOL',request_id,request,user)


def _confirmed_symbol_action(command: str, payload: GridKeepRequest, request: Request, user: dict) -> dict:
    uid=str(user['id'])
    if getattr(payload,'request_id',None) is not None:
        aid=_demo_stop_account(request,uid)
        if payload.run_id is None or payload.cycle_generation is None or payload.policy_revision is None:
            raise HTTPException(status_code=409,detail='Renew the confirmation: the original Grid, generation and revision are unconfirmed.')
        grids=GridRepository(request.app.state.database)
        existing=grids.symbol_action_request(uid,aid,str(payload.request_id),command)
        if existing:
            proof=[dict(symbol=payload.symbol.strip().upper(),cycleGeneration=str(payload.cycle_generation),policyRevision=payload.policy_revision)]
            if str(existing['run_id'])!=str(payload.run_id) or existing['stop_request_targets']!=proof:
                raise HTTPException(status_code=409,detail='This identifier already belongs to another operation.')
            return _symbol_action_request_result(existing)
        _require_grid_operation_idle(request,user)
        if command=='RESTART_SYMBOL':
            # Same account entry gate as the legacy RESTART admission (new requests only;
            # a replay of an existing UUID above never re-admits).
            _require_account_live_entry_enabled(request,uid,aid)
            # a held coin on this Demo account opens no new cycle (aid is Demo-only here).
            _require_no_native_protection_uncertainty(request,uid,aid,[payload.symbol.strip().upper()],'DEMO')
        try:
            row=grids.enqueue_symbol_action_request(uid,aid,str(payload.run_id),str(payload.request_id),
                payload.symbol.strip().upper(),str(payload.cycle_generation),payload.policy_revision,command)
        except ValueError as exc:
            raise HTTPException(status_code=409,detail=str(exc)) from exc
        return _symbol_action_request_result(row)
    _,run=_active_grid_or_409(request,uid)
    if run.get('trading_mode')=='DEMO':
        raise HTTPException(status_code=409,detail='Reload the page: an operation identifier is required.')
    # The existing Live symbol-only admission and native execution stay unchanged.
    _require_grid_operation_idle(request,user)
    return _symbol_command(command,payload,request,user)


@router.post("/grid/multi/stop-symbol", status_code=status.HTTP_202_ACCEPTED)
def stop_multi_grid_symbol(payload: GridKeepRequest, request: Request, user: CurrentUser) -> dict:
    return _confirmed_symbol_action('STOP_SYMBOL',payload,request,user)


@router.post("/grid/multi/keep-position-symbol", status_code=status.HTTP_202_ACCEPTED)
def keep_multi_grid_position(payload: GridKeepRequest, request: Request, user: CurrentUser) -> dict:
    return _confirmed_symbol_action('KEEP_POSITION',payload,request,user)


@router.post("/grid/multi/close-position-symbol", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(_require_grid_operation_idle)])
def close_multi_grid_position(payload: GridSymbolActionRequest, request: Request, user: CurrentUser) -> dict:
    return _symbol_command("CLOSE_POSITION", payload, request, user)


@router.post("/grid/multi/restart-symbol", status_code=status.HTTP_202_ACCEPTED)
def restart_multi_grid_symbol(payload: GridKeepRequest, request: Request, user: CurrentUser) -> dict:
    if payload.request_id is not None:
        # Demo: durable UUID identity; an original-UUID replay returns the same
        # command before the idle lock (the idle check applies to new admissions only).
        return _confirmed_symbol_action('RESTART_SYMBOL', payload, request, user)
    # Legacy (no UUID) path: same idle -> active run -> entry gate -> enqueue order as
    # before (the idle check was previously a route dependency, i.e. ran first).
    _require_grid_operation_idle(request, user)
    _, run = _active_grid_or_409(request, str(user["id"]))
    if run.get('trading_mode') == 'DEMO':
        raise HTTPException(status_code=409, detail='Reload the page: an operation identifier is required.')
    _require_account_live_entry_enabled(
        request, str(user["id"]), str(run["exchange_connection_id"]),
    )
    return _symbol_command("RESTART_SYMBOL", payload, request, user)


_AUTOMATION_POLICY_DEMO_ONLY_TEXT = 'Checking a Grid automation setting save is available only on the selected Demo account.'
_AUTOMATION_POLICY_IDENTITY_TEXT = 'Reload the page before changing Grid automation on Demo: an operation confirmation is required.'
_AUTOMATION_POLICY_NOT_FOUND_TEXT = 'The Grid automation setting save has not been found yet. This does not prove it will not arrive.'


def _automation_policy_account(request: Request, user_id: str) -> str:
    return _demo_setting_account(request, user_id, _AUTOMATION_POLICY_DEMO_ONLY_TEXT)


def _automation_policy_binding(account_id: str, payload: GridAutomationRequest) -> dict:
    if payload.request_id is None or payload.run_id is None:
        raise HTTPException(status_code=409, detail=_AUTOMATION_POLICY_IDENTITY_TEXT)
    symbol = payload.symbol.strip().upper()
    if not _AUTO_MARGIN_POLICY_SYMBOL.fullmatch(symbol):
        raise HTTPException(status_code=422, detail=DEMO_AUTOMATION_STALE_TEXT)
    try:
        return automation_binding(account_id, payload.run_id, symbol, payload.cycle_generation,
                                  payload.revision, payload.control, payload.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=DEMO_AUTOMATION_STALE_TEXT) from exc


def _identified_automation_policy(payload: GridAutomationRequest, request: Request, user: dict) -> dict:
    """Demo only: one automation switch save (shift / extra_sell) bound to one request UUID (same
    shared protocol as/0217/0228). Inside ONE identity-serialized transaction: stored original replay
    first (independent of busy/active run/status), then the UNCHANGED save on the same connection (5 s
    lock_timeout, existing run advisory lock, run -> coin admission, SOURCE_PAIRS/pencil/generation/
    revision checks, same UPDATE + pins/state + one journal row) and the APPLIED proof. A known refusal commits a
    REFUSED proof before the 409. No account-wide idle guard is added (the save keeps its own per-coin guard).

    The transient pre-write BUSY (advisory lock timeout) rolls the whole transaction back (no proof, no setting
    write) and answers the EXACT existing BUSY 409: the identity stays unknown (lookup 404) and the browser may
    retry the SAME UUID/body under its existing busy-only rule; it is admitted at most once."""
    user_id = str(user['id'])
    account_id = _automation_policy_account(request, user_id)
    binding = _automation_policy_binding(account_id, payload)
    if payload.enabled:
        _require_account_live_entry_enabled(request, user_id, account_id)  # existing guard (no-op on Demo)
    try:
        return _identified_setting_save(
            request, user_id, payload.request_id, binding, admit=admit_demo_automation_policy,
            current_of=current_automation_policy_of, result_of=automation_request_result,
            conflict_text=AUTOMATION_POLICY_CONFLICT_TEXT, account_idle_refusal=automation_no_account_idle_refusal)
    except AutomationBusy as exc:
        # The transaction has rolled back (nothing stored); same text/status as the legacy busy refusal.
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get('/grid/multi/automation-controls/requests/{request_id}')
def grid_automation_policy_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # read-only lookup of the original Demo automation setting save (see _setting_request_status).
    # Independent of the active run/status/busy; 404 is NOT proof that the original was not sent.
    return _setting_request_status(
        request, user, request_id, account_of=_automation_policy_account, find=find_demo_automation_policy_request,
        current_of=current_automation_policy_of, result_of=automation_request_result,
        not_found_text=_AUTOMATION_POLICY_NOT_FOUND_TEXT)


@router.post('/grid/multi/automation-controls/requests/{request_id}/seal')
def seal_grid_automation_policy_request(
    request_id: UUID, payload: GridAutomationRequest, request: Request, user: CurrentUser,
) -> dict:
    # explicit user seal of a never-admitted original; an APPLIED original is returned unchanged
    # (never undone); a stored REFUSED/SEALED original is returned unchanged. No setting write, no native call.
    return _seal_setting_request(
        request, user, request_id, payload, account_of=_automation_policy_account,
        binding_of=_automation_policy_binding, seal=seal_demo_automation_policy,
        current_of=current_automation_policy_of, result_of=automation_request_result,
        identity_text=_AUTOMATION_POLICY_IDENTITY_TEXT, conflict_text=AUTOMATION_POLICY_CONFLICT_TEXT)


@router.put("/grid/multi/automation-controls")
def set_grid_automation_controls(payload: GridAutomationRequest, request: Request, user: CurrentUser) -> dict:
    user_id = str(user['id'])
    identified = payload.request_id is not None or payload.run_id is not None
    if identified and _demo_setting_selected(request, user_id):
        # Demo only: durable original identity; replay precedes every busy/active/status check.
        return _identified_automation_policy(payload, request, user)
    # Every other request keeps the existing guard order (body -> active run -> Live entry guard for ON).
    _, run = _active_grid_or_409(request, user_id)
    if payload.enabled:
        _require_account_live_entry_enabled(request, user_id, str(run['exchange_connection_id']))
    if identified:
        # Not a selected Demo account: the explicit Demo-only refusal, nothing written.
        return _identified_automation_policy(payload, request, user)
    with request.app.state.database.connect() as db:
        demo = is_demo_run(db, run['id'])
    if demo:
        # a new Demo save requires the identity protocol (explicit safe block, nothing written); no
        # anonymous Demo fallback. The admission runs inside that protocol.
        raise HTTPException(status_code=409, detail=_AUTOMATION_POLICY_IDENTITY_TEXT)
    try:
        # the authenticated user and the SELECTED account (None when not selected) fence the Demo
        # run -> coin admission inside the save transaction (after its existing advisory lock); the active run
        # read above is not authoritative. Live/legacy runs (database mode) skip that admission (unchanged).
        # DemoSettingRefused is a ValueError -> the existing 409 mapping.
        return {"ok": True, **update_controls(request.app.state.database, run, user_id, payload,
                                              account_id=_grid_account_id(request, user_id))}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


_AUTO_MARGIN_POLICY_DEMO_ONLY_TEXT = 'Checking an auto top-up setting save is available only on the selected Demo account.'
_AUTO_MARGIN_POLICY_IDENTITY_TEXT = 'Refresh the page before changing auto top-up on Demo: operation confirmation is required.'
_AUTO_MARGIN_POLICY_NOT_FOUND_TEXT = 'The auto top-up setting save has not been found yet. It was not sent again.'
_AUTO_MARGIN_POLICY_SYMBOL = re.compile(r'[A-Z0-9]{3,30}')


def _demo_setting_account(request: Request, user_id: str, demo_only_text: str) -> str:
    # the setting identity protocol is Demo-only and scoped to the SELECTED Demo account.
    account_id = _grid_account_id(request, user_id)
    account = ProfileRepository(request.app.state.database).exchange_connection(user_id, account_id) if account_id else None
    if not account or account['trading_mode'] != 'DEMO':
        raise HTTPException(status_code=409, detail=demo_only_text)
    return str(account_id)


def _auto_margin_policy_account(request: Request, user_id: str) -> str:
    return _demo_setting_account(request, user_id, _AUTO_MARGIN_POLICY_DEMO_ONLY_TEXT)


def _auto_margin_policy_binding(account_id: str, payload: GridAutoMarginPolicyRequest) -> dict:
    if payload.request_id is None or payload.run_id is None:
        raise HTTPException(status_code=409, detail=_AUTO_MARGIN_POLICY_IDENTITY_TEXT)
    symbol = payload.symbol.strip().upper()
    if not _AUTO_MARGIN_POLICY_SYMBOL.fullmatch(symbol):
        raise HTTPException(status_code=422, detail=DEMO_SETTING_STALE_TEXT)
    try:
        return policy_binding(account_id, payload.run_id, symbol, payload.cycle_generation,
                              payload.policy_revision, payload.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=DEMO_SETTING_STALE_TEXT) from exc


class _SameTransactionDatabase:
    """Hands the CALLER's open transaction to an existing guard written against `database.connect()`,
    so the unchanged guard SQL runs inside that transaction (no second connection, no new lock)."""

    def __init__(self, connection):
        self._connection = connection

    @contextmanager
    def connect(self):
        yield self._connection


def _auto_margin_policy_idle_refusal(user_id: str, account_id: str):
    """the EXISTING account financial idle guard (`require_grid_idle`, same predicates and
    same refusal text as the former route dependency) evaluated inside the identity-serialized admission
    transaction. Returns its refusal text or None; never writes, never calls an exchange."""
    def refusal(connection) -> str | None:
        try:
            require_grid_idle(_SameTransactionDatabase(connection), user_id, account_id)
        except HTTPException as exc:
            return str(exc.detail)
        return None
    return refusal


def _identified_auto_margin_policy(payload: GridAutoMarginPolicyRequest, request: Request, user: dict) -> dict:
    """Demo only: one configuration save bound to one request UUID.

    Inside ONE transaction, serialized by the request identity: a stored original replays (also while
    the account is busy); otherwise the existing account idle guard, then the unchanged
    admission + revision CAS run before any policy write. The APPLIED/REFUSED proof commits in that
    transaction; a refusal (incl. "account busy") is committed BEFORE the 409 is raised, so a late copy
    of the same identity can never be admitted after the guard clears. A replay returns the stored
    original (APPLIED: 200 with the original revision; REFUSED/SEALED: 409 with the stored text).
    No native call, no command, no transfer."""
    user_id = str(user['id'])
    account_id = _auto_margin_policy_account(request, user_id)
    binding = _auto_margin_policy_binding(account_id, payload)
    if payload.enabled:
        _require_account_live_entry_enabled(request, user_id, account_id)  # existing guard (no-op on Demo)
    return _identified_setting_save(
        request, user_id, payload.request_id, binding, admit=admit_demo_auto_margin_policy,
        current_of=current_policy_of, result_of=policy_request_result, conflict_text=AUTO_MARGIN_POLICY_CONFLICT_TEXT)


def _identified_setting_save(request: Request, user_id: str, request_id, binding: dict, *, admit, current_of,
                             result_of, conflict_text: str, account_idle_refusal=None) -> dict:
    """ shared transport of one identified Demo setting save (auto-margin, downside).

    ONE transaction serialized by the request identity (see grid_setting_policy_requests): a stored original
    replays first (also while the account is busy); for a new identity the EXISTING account idle guard runs
    on the same connection, then the feature's unchanged admission + CAS. The APPLIED/REFUSED proof commits
    in that transaction; a refusal is answered (409) only AFTER the commit. No native call/command/transfer.

    `account_idle_refusal` (optional) replaces the default account idle guard for a feature whose
    existing save has its OWN guard (automation: per-run/per-coin admission). Default None = the unchanged
    `_auto_margin_policy_idle_refusal` for every existing consumer. Any other exception (e.g. a transient
    pre-write busy of the feature) propagates after the transaction rolled back."""
    if account_idle_refusal is None:
        account_idle_refusal = _auto_margin_policy_idle_refusal(user_id, binding['accountId'])
    try:
        with request.app.state.database.connect() as db:
            row, _created = admit(
                db, user_id=user_id, request_id=str(request_id), binding=binding,
                account_idle_refusal=account_idle_refusal)
            current = current_of(db, row)
    except PolicyRequestConflict as exc:
        raise HTTPException(status_code=409, detail=conflict_text) from exc
    except DemoSettingRefused as exc:  # never admissible for this account (nothing written)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # The transaction above has committed; only now answer a refusal.
    if row['disposition'] != AUTO_MARGIN_POLICY_APPLIED:
        raise HTTPException(status_code=409, detail=row['detail'])
    return result_of(row, current)


def _setting_request_status(request: Request, user: dict, request_id, *, account_of, find, current_of, result_of,
                            not_found_text: str) -> dict:
    """Shared read-only lookup of an original Demo setting save; independent of the active run, pending
    commands and the operation lock. 404 is NOT proof that the original was not sent. No write/native call."""
    user_id = str(user['id'])
    account_id = account_of(request, user_id)
    with request.app.state.database.connect() as db:
        row = find(db, user_id=user_id, account_id=account_id, request_id=str(request_id))
        current = current_of(db, row) if row else None
    if not row:
        raise HTTPException(status_code=404, detail=not_found_text)
    return result_of(row, current)


def _seal_setting_request(request: Request, user: dict, request_id, payload, *, account_of, binding_of, seal,
                          current_of, result_of, identity_text: str, conflict_text: str) -> dict:
    """Shared explicit seal: returns the original if it exists (an APPLIED setting is NOT cancelled or
    reverted); otherwise binds the identity to a SEALED tombstone. No setting write/command/native call."""
    user_id = str(user['id'])
    account_id = account_of(request, user_id)
    if payload.request_id is None or payload.request_id != request_id:
        raise HTTPException(status_code=409, detail=identity_text)
    binding = binding_of(account_id, payload)
    try:
        with request.app.state.database.connect() as db:
            row = seal(db, user_id=user_id, request_id=str(request_id), binding=binding)
            current = current_of(db, row)
    except PolicyRequestConflict as exc:
        raise HTTPException(status_code=409, detail=conflict_text) from exc
    except DemoSettingRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return result_of(row, current)


@router.get('/grid/multi/auto-margin-policy/requests/{request_id}')
def grid_auto_margin_policy_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # read-only lookup of the original Demo setting save; independent of the active run and
    # of the operation lock. 404 is NOT proof that the original was not sent. No write, no native call.
    return _setting_request_status(
        request, user, request_id, account_of=_auto_margin_policy_account, find=find_demo_auto_margin_policy_request,
        current_of=current_policy_of, result_of=policy_request_result, not_found_text=_AUTO_MARGIN_POLICY_NOT_FOUND_TEXT)


@router.post('/grid/multi/auto-margin-policy/requests/{request_id}/seal')
def seal_grid_auto_margin_policy_request(
    request_id: UUID, payload: GridAutoMarginPolicyRequest, request: Request, user: CurrentUser,
) -> dict:
    # explicit user action after an unconfirmed send. Returns the original if it exists (an
    # APPLIED setting is NOT cancelled or reverted); otherwise binds the identity to a SEALED tombstone.
    # Non-financial: no policy write, no command, no native call.
    return _seal_setting_request(
        request, user, request_id, payload, account_of=_auto_margin_policy_account,
        binding_of=_auto_margin_policy_binding, seal=seal_demo_auto_margin_policy, current_of=current_policy_of,
        result_of=policy_request_result, identity_text=_AUTO_MARGIN_POLICY_IDENTITY_TEXT,
        conflict_text=AUTO_MARGIN_POLICY_CONFLICT_TEXT)


def _demo_setting_selected(request: Request, user_id: str) -> bool:
    try:
        _demo_setting_account(request, user_id, '')
    except HTTPException:
        return False
    return True


def _auto_margin_policy_selected_demo(request: Request, user_id: str) -> bool:
    return _demo_setting_selected(request, user_id)


@router.put("/grid/multi/auto-margin-policy")
def set_multi_grid_auto_margin_policy(payload: GridAutoMarginPolicyRequest, request: Request, user: CurrentUser) -> dict:
    # the account idle guard is applied explicitly here instead of as a route dependency, so
    # an identified Demo save can be refused DURABLY (proof stored before the 409) inside its identity-
    # serialized admission. Every other request runs the SAME `_require_grid_operation_idle` first,
    # exactly as the former dependency did (anonymous Demo, Live/legacy, identity on a non-Demo account).
    identified = payload.request_id is not None or payload.run_id is not None
    if identified and _auto_margin_policy_selected_demo(request, str(user['id'])):
        # Demo only: durable original identity; see _identified_auto_margin_policy.
        return _identified_auto_margin_policy(payload, request, user)
    _require_grid_operation_idle(request, user)
    if identified:
        # Not a selected Demo account: the explicit Demo-only refusal, nothing written.
        return _identified_auto_margin_policy(payload, request, user)
    _, run = _active_grid_or_409(request, str(user["id"]))
    if payload.enabled:
        _require_account_live_entry_enabled(request,str(user['id']),str(run['exchange_connection_id']))
    with request.app.state.database.connect() as db:
        if is_demo_run(db, run['id']):
            # a new Demo save requires the identity protocol (explicit safe block, nothing
            # written); no anonymous Demo fallback. The admission runs inside that protocol.
            raise HTTPException(status_code=409, detail=_AUTO_MARGIN_POLICY_IDENTITY_TEXT)
        # Legacy (non-Demo) path: unchanged statement and refusal.
        row = db.execute("""UPDATE grid_run_symbols SET auto_margin_enabled=%s,
            auto_margin_retained_generation=CASE WHEN status='POSITION_ONLY' THEN cycle_generation ELSE NULL END,
            auto_margin_revision=auto_margin_revision+1, auto_margin_observation=NULL, updated_at=now()
            WHERE run_id=%s AND symbol=%s AND status IN ('RUNNING','POSITION_ONLY')
              AND cycle_generation=%s AND auto_margin_revision=%s
            RETURNING symbol,auto_margin_enabled,auto_margin_revision""",
            (payload.enabled, run['id'], payload.symbol.strip().upper(),
             payload.cycle_generation, payload.policy_revision)).fetchone()
        if not row:
            raise HTTPException(status_code=409, detail="The cycle or auto margin setting changed. Refresh the card.")
    return {"ok": True, **row}


_DOWNSIDE_POLICY_DEMO_ONLY_TEXT = 'Checking a downside-exit protection save is available only on the selected Demo account.'
_DOWNSIDE_POLICY_IDENTITY_TEXT = 'Refresh the page before changing downside-exit protection on Demo: operation confirmation is required.'
_DOWNSIDE_POLICY_NOT_FOUND_TEXT = 'The downside-exit protection setting save has not been found yet. It was not sent again.'


def _downside_policy_account(request: Request, user_id: str) -> str:
    return _demo_setting_account(request, user_id, _DOWNSIDE_POLICY_DEMO_ONLY_TEXT)


def _downside_policy_binding(account_id: str, payload: GridDownsidePolicyRequest) -> dict:
    if payload.request_id is None or payload.run_id is None:
        raise HTTPException(status_code=409, detail=_DOWNSIDE_POLICY_IDENTITY_TEXT)
    symbol = payload.symbol.strip().upper()
    if not _AUTO_MARGIN_POLICY_SYMBOL.fullmatch(symbol):
        raise HTTPException(status_code=422, detail=DEMO_DOWNSIDE_STALE_TEXT)
    try:
        return downside_binding(account_id, payload.run_id, symbol, payload.cycle_generation,
                                payload.policy_revision, payload.enabled, payload.profit_buffer_pct)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=DEMO_DOWNSIDE_STALE_TEXT) from exc


def _identified_downside_policy(payload: GridDownsidePolicyRequest, request: Request, user: dict) -> dict:
    """Demo only: one downside configuration save bound to one request UUID (same shared protocol
    as auto-margin). The unchanged run -> coin admission + generation/revision CAS runs
    inside the identity-serialized transaction after the existing account idle guard. A replay returns the
    stored original (APPLIED: 200; REFUSED/SEALED: 409 with the stored text). The legacy route never called
    the Live-entry guard for this setting; none is added. No native call, no command, no close."""
    user_id = str(user['id'])
    account_id = _downside_policy_account(request, user_id)
    binding = _downside_policy_binding(account_id, payload)
    return _identified_setting_save(
        request, user_id, payload.request_id, binding, admit=admit_demo_downside_policy,
        current_of=current_downside_policy_of, result_of=downside_request_result,
        conflict_text=DOWNSIDE_POLICY_CONFLICT_TEXT)


@router.get('/grid/multi/downside-policy/requests/{request_id}')
def grid_downside_policy_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # read-only lookup of the original Demo downside setting save (see _setting_request_status).
    return _setting_request_status(
        request, user, request_id, account_of=_downside_policy_account, find=find_demo_downside_policy_request,
        current_of=current_downside_policy_of, result_of=downside_request_result,
        not_found_text=_DOWNSIDE_POLICY_NOT_FOUND_TEXT)


@router.post('/grid/multi/downside-policy/requests/{request_id}/seal')
def seal_grid_downside_policy_request(
    request_id: UUID, payload: GridDownsidePolicyRequest, request: Request, user: CurrentUser,
) -> dict:
    # explicit user seal of a never-admitted original; an APPLIED original is returned unchanged.
    return _seal_setting_request(
        request, user, request_id, payload, account_of=_downside_policy_account,
        binding_of=_downside_policy_binding, seal=seal_demo_downside_policy, current_of=current_downside_policy_of,
        result_of=downside_request_result, identity_text=_DOWNSIDE_POLICY_IDENTITY_TEXT,
        conflict_text=DOWNSIDE_POLICY_CONFLICT_TEXT)


@router.put("/grid/multi/downside-policy")
def set_multi_grid_downside_policy(payload: GridDownsidePolicyRequest, request: Request, user: CurrentUser) -> dict:
    # the existing account idle guard is applied explicitly here instead of as a route dependency
    # (same pattern as auto-margin), so an identified Demo save can be refused DURABLY inside its
    # identity-serialized admission. Every other request runs the SAME `_require_grid_operation_idle` FIRST,
    # exactly as the former dependency did (anonymous Demo, Live/legacy, identity on a non-Demo account).
    user_id = str(user["id"])
    identified = payload.request_id is not None or payload.run_id is not None
    if identified and _demo_setting_selected(request, user_id):
        return _identified_downside_policy(payload, request, user)
    _require_grid_operation_idle(request, user)
    if identified:
        # Not a selected Demo account: the explicit Demo-only refusal, nothing written.
        return _identified_downside_policy(payload, request, user)
    grids, run = _active_grid_or_409(request, user_id)
    with request.app.state.database.connect() as db:
        if is_demo_run(db, run['id']):
            # a new Demo save requires the identity protocol (explicit safe block, nothing written);
            # no anonymous Demo fallback. The admission runs inside that protocol.
            raise HTTPException(status_code=409, detail=_DOWNSIDE_POLICY_IDENTITY_TEXT)
        # Legacy (non-Demo) path: unchanged statement and refusal.
        row = db.execute("""UPDATE grid_run_symbols SET downside_protection_enabled=%s,
            downside_profit_buffer_pct=%s, downside_protection_revision=downside_protection_revision+1,
            downside_protection_state=NULL, updated_at=now()
            WHERE run_id=%s AND symbol=%s AND status='RUNNING'
              AND cycle_generation=%s AND downside_protection_revision=%s
            RETURNING symbol,downside_protection_revision""",
            (payload.enabled, payload.profit_buffer_pct, run['id'], payload.symbol.strip().upper(),
             payload.cycle_generation, payload.policy_revision)).fetchone()
        if not row:
            raise HTTPException(status_code=409, detail="The cycle has changed or protective closure has already begun. Update your card.")
    return {"ok": True, **row}


@router.get('/grid/multi/buy-policy/request')
def grid_buy_policy_request_status(
    request: Request, user: CurrentUser, runId: UUID, symbol: str,
    cycleGeneration: UUID, policyRevision: int, buyPaused: bool,
    commandId: int | None = None,
) -> dict:
    user_id = str(user['id'])
    account_id = _grid_account_id(request, user_id)
    account = ProfileRepository(request.app.state.database).exchange_connection(user_id, account_id) if account_id else None
    if not account or account['trading_mode'] != 'DEMO':
        raise HTTPException(status_code=409, detail='BUY command recovery is available only on the selected Demo account.')
    if policyRevision < 0 or (commandId is not None and commandId <= 0):
        raise HTTPException(status_code=422, detail='Invalid BUY command proof.')
    try:
        row = GridRepository(request.app.state.database).buy_policy_request(
            user_id, account_id, str(runId), symbol.strip().upper(),
            str(cycleGeneration), policyRevision, buyPaused, commandId)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not row:
        raise HTTPException(status_code=404, detail='The original BUY command has not been found yet. No duplicate command was sent.')
    return dict(commandId=row['id'], status=row['status'], error=row.get('error_text'),
                symbol=row['symbol'], action=row['command'])


@router.put("/grid/multi/buy-policy", dependencies=[Depends(_require_grid_operation_idle)])
def set_multi_grid_buy_policy(
    payload: GridBuyPolicyRequest, request: Request, user: CurrentUser,
) -> dict:
    user_id = str(user["id"])
    grids, run = _active_grid_or_409(request, user_id)
    symbol = payload.symbol.strip().upper()
    _, rows, _ = grids.run_view(str(run["id"]))
    row = next((row for row in rows if row["symbol"] == symbol), None)
    if not row or row["status"] != "RUNNING":
        raise HTTPException(status_code=409, detail="The BUY pause is available only for a running Grid.")
    if (str(row.get('cycle_generation')) != str(payload.cycle_generation) or
            row.get('buy_policy_revision') != payload.policy_revision):
        raise HTTPException(status_code=409, detail='The BUY cycle or policy has changed. Update your card.')
    if not payload.buy_paused and (row.get("buy_pause_command_id") or row.get("buy_pause_state") != "PAUSED"):
        raise HTTPException(status_code=409, detail="First, wait for the confirmed cancellation of BUY.")
    try:
        command_id = grids.enqueue(user_id, str(run["id"]),
                                   "PAUSE_BUYS" if payload.buy_paused else "RESUME_BUYS", symbol=symbol,
                                   expected_generation=str(payload.cycle_generation), expected_revision=payload.policy_revision)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "commandId": command_id, "symbol": symbol}


def _cycle_request_account(request: Request, user_id: str) -> str:
    account_id = _grid_account_id(request, user_id)
    account = ProfileRepository(request.app.state.database).exchange_connection(user_id, account_id) if account_id else None
    if not account or account['trading_mode'] != 'DEMO':
        raise HTTPException(status_code=409, detail='Cycle command recovery is available only on the selected Demo account.')
    return account_id


def _cycle_request_result(row: dict) -> dict:
    saved = row['cycle_request_payload']
    return dict(ok=True, runId=str(row['run_id']), commandId=row['id'], status=row['status'],
                error=row.get('error_text'), symbols=saved['symbols'],
                stopAfterCycle=saved['request']['stopAfterCycle'])


@router.get('/grid/multi/cycle-policy/requests/{request_id}')
def grid_cycle_policy_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    user_id = str(user['id'])
    account_id = _cycle_request_account(request, user_id)
    row = GridRepository(request.app.state.database).cycle_policy_request(user_id, account_id, str(request_id))
    if not row:
        raise HTTPException(status_code=404, detail='No command with this identifier has been found yet. No duplicate command was sent.')
    return _cycle_request_result(row)


@router.put("/grid/multi/cycle-policy", dependencies=[Depends(_require_grid_operation_idle)])
def set_multi_grid_cycle_policy(
    payload: GridCyclePolicyRequest, request: Request, user: CurrentUser,
) -> dict:
    user_id = str(user["id"])
    recovery_request = None
    if payload.request_id:
        account_id = _cycle_request_account(request, user_id)
        if not payload.targets:
            raise HTTPException(status_code=409, detail='Refresh the cycle confirmation: generation and revision are unconfirmed.')
        recovery_request = dict(runId=str(payload.run_id), symbol=payload.symbol.strip().upper() if payload.symbol else None,
                                stopAfterCycle=payload.stop_after_cycle,
                                targets=sorted([row.model_dump(by_alias=True, mode='json') for row in payload.targets], key=lambda row: row['symbol']))
        existing = GridRepository(request.app.state.database).cycle_policy_request(user_id, account_id, str(payload.request_id))
        if existing:
            if existing['cycle_request_payload']['request'] != recovery_request:
                raise HTTPException(status_code=409, detail='This operation identifier already belongs to a different cycle change.')
            return _cycle_request_result(existing)
        with request.app.state.database.connect() as connection:
            worker = connection.execute('SELECT worker_id,cycle_context_worker_id FROM grid_worker_heartbeat').fetchone()
        if not worker or worker['worker_id'] != worker['cycle_context_worker_id']:
            raise HTTPException(status_code=409, detail='The worker has not confirmed generation protection yet. Confirm again after the update.')
    grids, run = _active_grid_or_409(request, user_id)
    if recovery_request and str(run['id']) != str(payload.run_id):
        raise HTTPException(status_code=409, detail='The Grid session has changed. Refresh the confirmation.')
    if not recovery_request and run.get('trading_mode') == 'DEMO':
        raise HTTPException(status_code=409, detail='Refresh the page before changing Demo cycles: an operation identifier is required.')
    symbol = payload.symbol.strip().upper() if payload.symbol else None
    _, rows, _ = grids.run_view(str(run["id"]))
    eligible = [
        row for row in rows
        if row["status"] in {"STARTING", "ENTERING", "RUNNING", "RESTARTING"}
        and (symbol is None or row["symbol"] == symbol)
    ]
    if not eligible:
        detail = (
            "The coin has already completed or cannot start a new cycle."
            if symbol else "There are no coins in the session for which you can change the continuation of cycles."
        )
        raise HTTPException(status_code=409, detail=detail)
    command = "STOP_AFTER_CYCLE" if payload.stop_after_cycle else "RESUME_CYCLES"
    if recovery_request:
        try:
            row = grids.enqueue_cycle_policy(user_id, account_id, str(run['id']), str(payload.request_id), command, symbol,
                dict(request=recovery_request, symbols=[str(row['symbol']) for row in eligible]))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _cycle_request_result(row)
    command_id = grids.enqueue(
        user_id, str(run["id"]), command, symbol=symbol,
    )
    return {
        "ok": True,
        "runId": str(run["id"]),
        "commandId": command_id,
        "symbols": [str(row["symbol"]) for row in eligible],
        "stopAfterCycle": payload.stop_after_cycle,
    }


def _config_with_added_symbol(
    service: MultiGridService, user_id: str, symbol: str, investment: Decimal,
) -> MultiGridConfigRequest:
    raw = service.config(user_id)
    rows = list(raw["symbols"])
    normalized = symbol.strip().upper()
    found = False
    for row in rows:
        if row["symbol"] == normalized:
            row["enabled"] = True
            row["investmentUsdt"] = format(investment, "f")
            found = True
    if not found:
        if len(rows) >= 12:
            raise ValueError("You can configure no more than 12 coins at a time.")
        rows.append({
            "symbol": normalized, "enabled": True,
            "investmentUsdt": format(investment, "f"),
            "stopLossPct": raw.get("stopLossPct"),
        })
    raw["symbols"] = rows
    if raw["investmentMode"] == "ALL":
        raw["sharedInvestmentUsdt"] = format(investment, "f")
    return MultiGridConfigRequest.model_validate(raw)


@router.post("/grid/multi/calculate-symbol")
def calculate_multi_grid_symbol(
    payload: GridAddSymbolRequest, request: Request, user: CurrentUser,
) -> dict:
    user_id = str(user["id"])
    service = _multi_grid_service(request)
    try:
        config = _config_with_added_symbol(service, user_id, payload.symbol, payload.investment_usdt)
        quote = service.calculate_new_exposure(user_id, config, {payload.symbol})
        plan = next((item for item in quote["plans"] if item["symbol"] == payload.symbol.strip().upper()), None)
        if not plan:
            raise ValueError("No calculation was received for the new coin.")
        return {"symbol": plan["symbol"], "normal": plan["normal"], "plan": plan}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/grid/multi/add-symbol", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(_require_grid_operation_idle)])
def add_multi_grid_symbol(
    payload: GridAddSymbolRequest, request: Request, user: CurrentUser,
) -> dict:
    user_id = str(user["id"])
    grids, run = _active_grid_or_409(request, user_id)
    service = _multi_grid_service(request)
    symbol = payload.symbol.strip().upper()
    _require_account_live_entry_enabled(
        request, user_id, str(run["exchange_connection_id"]),
    )
    _require_no_native_protection_uncertainty(  # Demo only
        request, user_id, str(run["exchange_connection_id"]), [symbol], run.get("trading_mode"),
    )
    _, existing, _ = grids.run_view(str(run["id"]))
    if any(row["symbol"] == symbol and row["status"] not in {"STOPPED", "STOPPED_BY_SL", "ERROR"} for row in existing):
        raise HTTPException(status_code=409, detail="This coin is already in the active Grid session.")
    try:
        config = _config_with_added_symbol(service, user_id, symbol, payload.investment_usdt)
        quote = service.calculate_new_exposure(
            user_id, config, {symbol},
            exchange_connection_id=str(run["exchange_connection_id"]),
        )
        plan = next((item for item in quote["plans"] if item["symbol"] == symbol), None)
        if not plan:
            raise ValueError("No calculation was received for the new coin.")
        if not plan["normal"]:
            blockers = [str(message) for message in plan.get("blockers") or []]
            raise ValueError(
                "The new coin did not pass the calculator: "
                + ("; ".join(blockers) or "reason not received.")
            )
        service.save(user_id, config)
        grids.add_run_symbol(str(run["id"]), plan)
        grids.enqueue(user_id, str(run["id"]), "START_SYMBOL", symbol=symbol)
        return {"symbol": symbol, "plan": plan, "config": service.config(user_id)}
    except GridSymbolAlreadyActiveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="This coin has already been added to the session.") from exc
    except ExchangeConnectionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/grid/multi/additions/availability")
def grid_addition_availability(request: Request, user: CurrentUser) -> dict:
    grids, run = _active_grid_or_409(request, str(user['id']))
    return {'conflicts': grids.addition_conflicts(str(user['id']), str(run['exchange_connection_id']))}


def _calculate_grid_additions(payload: MultiGridEnvelope, request: Request, user: dict) -> tuple:
    user_id = str(user['id'])
    grids, run = _active_grid_or_409(request, user_id)
    if run['status'] != 'RUNNING' or run.get('stop_requested'):
        raise ValueError('Adding is only available during a running session.')
    config = payload.config
    targets = [row.symbol.strip().upper() for row in config.symbols if row.enabled]
    if not targets or len(set(targets)) != len(targets):
        raise ValueError('Select different coins to add.')
    config = config.model_copy(update={'symbols': [row.model_copy(update={'symbol':row.symbol.strip().upper()}) for row in config.symbols if row.enabled]})
    conflicts = grids.addition_conflicts(user_id, str(run['exchange_connection_id']))
    occupied = [row for row in conflicts if row['symbol'] in targets]
    if occupied:
        raise ValueError('Coins are already taken: ' + ', '.join(row['symbol']+' · '+row['owner'] for row in occupied))
    if len({row['symbol'] for row in conflicts if row['owner']=='GRID'})+len(targets)>12:
        raise ValueError('There can be no more than 12 active coins in a session.')
    service = _multi_grid_service(request)
    baseline = service.config(user_id)
    raw = config.model_dump(mode='json', by_alias=True)
    for field in ('sessionProfitProtectionEnabled','sessionProfitActivationRiskPct','sessionProfitRetainPeakPct','sessionProfitMaxGivebackRiskPct','sessionEnoughProfitUsdt'):
        raw[field] = baseline.get(field)
    config = MultiGridConfigRequest.model_validate(raw)
    quote = service.calculate_new_exposure(user_id,config,set(targets),exchange_connection_id=str(run['exchange_connection_id']))
    return grids,run,config,quote


@router.post("/grid/multi/calculate-additions")
def calculate_grid_additions(payload: MultiGridEnvelope, request: Request, user: CurrentUser) -> dict:
    try:
        return _calculate_grid_additions(payload, request, user)[3]
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/grid/multi/add-symbols", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(_require_grid_operation_idle)])
def add_grid_symbols(payload: MultiGridEnvelope, request: Request, user: CurrentUser) -> dict:
    try:
        grids,run,config,quote = _calculate_grid_additions(payload,request,user)
        _require_account_live_entry_enabled(request,str(user['id']),str(run['exchange_connection_id']))
        _require_no_native_protection_uncertainty(  # Demo only
            request, str(user['id']), str(run['exchange_connection_id']),
            [plan['symbol'] for plan in quote['plans']], run.get('trading_mode'))
        if not grids.worker_online():
            raise ValueError('The Grid trading command service is unavailable.')
        if not quote['normal']:
            raise ValueError('Addition blocked: fix calculator errors for all coins.')
        symbols = grids.add_run_symbols(str(user['id']),str(run['id']),quote['plans'],config.model_dump(mode='json',by_alias=True))
        # STARTING symbols are picked up by the ordinary monitor; no new session.
        return {'runId': str(run['id']), 'symbols': symbols, 'quote': quote, 'status': 'STARTING'}
    except GridSymbolAlreadyActiveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail='Coins have already been added; check the session status.') from exc
    except BybitError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


from .models import GridExtraBuyQuoteRequest, GridExtraBuyApplyRequest
from .models import GridLifebuoyQuoteRequest, GridLifebuoyActionRequest


@router.get('/grid/multi/lifebuoy-history')
def grid_lifebuoy_history(request: Request, user: CurrentUser,
                         account_id: str = Query(alias='accountId')) -> dict:
    if not _scoped_profiles(request).exchange_connection(str(user['id']),account_id):
        raise HTTPException(status_code=404,detail='Exchange account not found.')
    from .grid_lifebuoy_reports import history
    return {'items':history(request.app.state.database,str(user['id']),account_id)}


@router.post('/grid/multi/lifebuoy/quote')
def quote_grid_lifebuoy(payload: GridLifebuoyQuoteRequest, request: Request, user: CurrentUser) -> dict:
    try:
        config={k:(v if k=='useExistingMargin' else str(v)) for k,v in payload.model_dump(by_alias=True).items()
                if k not in {'symbol','cycleGeneration'}}
        return _multi_grid_service(request).lifebuoy(str(user['id']),symbol=payload.symbol.strip().upper(),
            generation=payload.cycle_generation,config=config)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.post('/grid/multi/lifebuoy/apply')
def apply_grid_lifebuoy(payload: GridLifebuoyActionRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).lifebuoy(str(user['id']),session_id=str(payload.session_id),action='apply')
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.post('/grid/multi/lifebuoy/stop')
def stop_grid_lifebuoy(payload: GridLifebuoyActionRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).lifebuoy(str(user['id']),session_id=str(payload.session_id),action='stop')
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/grid/multi/lifebuoy/cancel')
def cancel_grid_lifebuoy(payload: GridLifebuoyActionRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).lifebuoy(str(user['id']),session_id=str(payload.session_id),action='cancel')
    except ValueError as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.get('/grid/multi/lifebuoy/{session_id}')
def get_grid_lifebuoy(session_id: UUID, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).lifebuoy(str(user['id']),session_id=str(session_id),action='get')
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/grid/multi/extra-buy/quote')
def quote_grid_extra_buy(payload: GridExtraBuyQuoteRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).extra_buy(str(user['id']),symbol=payload.symbol.strip().upper(),
            count=payload.count,generation=payload.cycle_generation)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.post('/grid/multi/extra-buy/apply')
def apply_grid_extra_buy(payload: GridExtraBuyApplyRequest, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).extra_buy(str(user['id']),batch_id=str(payload.batch_id),apply=True)
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.get('/grid/multi/extra-buy/{batch_id}')
def get_grid_extra_buy(batch_id: UUID, request: Request, user: CurrentUser) -> dict:
    try:
        return _multi_grid_service(request).extra_buy(str(user['id']),batch_id=str(batch_id))
    except (ValueError, ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post("/grid/multi/position-control-quote")
def quote_grid_position_control(
    payload: GridPositionQuoteRequest, request: Request, user: CurrentUser,
) -> dict:
    user_id = str(user["id"])
    grids, run = _active_grid_or_409(request, user_id)
    _, symbols, _ = grids.run_view(str(run["id"]))
    symbol = payload.symbol.strip().upper()
    current = next((row for row in symbols if row["symbol"] == symbol), None)
    if not current:
        raise HTTPException(status_code=404, detail="The coin was not found in the current session.")
    try:
        return _multi_grid_service(request).quote_position_control(
            user_id, symbol, payload.action, amount=payload.amount_usdt,
            take_profit=payload.take_profit, stop_loss=payload.stop_loss,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ExchangeConnectionError, BybitError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _demo_margin_account(request: Request, user_id: str) -> str:
    account_id = _grid_account_id(request, user_id)
    account = ProfileRepository(request.app.state.database).exchange_connection(user_id, account_id) if account_id else None
    if not account or account['trading_mode'] != 'DEMO':
        raise HTTPException(status_code=409, detail=margin_requests.DEMO_ONLY_TEXT)
    return account_id


def _margin_binding(account_id: str, payload: GridMarginAddRequest, *, check_amount: bool) -> dict:
    """ exact Demo binding. Missing context = 409 (explicit refusal, never the legacy path);
    malformed values = 422. Nothing is stored for either."""
    if payload.action != 'MARGIN':
        raise HTTPException(status_code=422, detail='Incorrect command to add margin.')
    if payload.run_id is None or payload.cycle_generation is None or payload.reviewed_amount_usdt is None:
        raise HTTPException(status_code=409, detail=margin_requests.CONTEXT_TEXT)
    try:
        binding = margin_requests.margin_request_binding(
            account_id, str(payload.run_id), payload.symbol, str(payload.cycle_generation),
            payload.reviewed_amount_usdt)
        # The legacy amount field must carry the same exact value (it is never used instead of the binding).
        if check_amount and (payload.amount_usdt is None
                             or margin_requests.amount_text(payload.amount_usdt) != binding['amountUsdt']):
            raise ValueError('amount')
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(status_code=422, detail=margin_requests.MALFORMED_TEXT) from exc
    return binding


def _refused_margin_add(database, user_id: str, request_id: str, binding: dict, refusal: HTTPException) -> dict:
    """A Demo identity refused before admission gets a durable exact-ID REFUSED tombstone (the client resolves
    it only through the read-only lookup, never from the HTTP status) so a late copy can never be admitted."""
    try:
        row = margin_requests.refuse_margin_request(database, user_id, request_id, binding, str(refusal.detail))
    except margin_requests.MarginRequestConflict as exc:
        raise HTTPException(status_code=409, detail=margin_requests.CONFLICT_TEXT) from exc
    except margin_requests.MarginRequestRefused:
        raise refusal  # no owned Demo run for this account: the identity can never be admitted either
    if margin_requests.disposition_of(row) is None:
        return margin_requests.margin_request_result(row)  # a concurrent copy of the SAME identity was admitted
    raise refusal


def _confirmed_margin_add(payload: GridMarginAddRequest, request: Request, user: dict) -> dict:
    """Demo only: one request UUID = exactly one ADD_MARGIN command, forever."""
    user_id = str(user['id'])
    account_id = _demo_margin_account(request, user_id)
    binding = _margin_binding(account_id, payload, check_amount=True)
    database = request.app.state.database
    request_id = str(payload.request_id)
    existing = margin_requests.request_owner(database, user_id, request_id)
    if existing:
        # Replay of the original identity: its exact proof/status (also a tombstone), BEFORE the idle guard,
        # active-run checks and quote, so it also answers after DONE, after the run ended, after a restart.
        if existing['command'] != 'ADD_MARGIN' or margin_requests.binding_of(existing) != binding:
            raise HTTPException(status_code=409, detail=margin_requests.CONFLICT_TEXT)
        return margin_requests.margin_request_result(existing)
    service = _multi_grid_service(request)

    def fresh_quote() -> dict:
        # Existing submit re-quote ( Demo funds/reserves, 4-decimal round-down) of the EXACT reviewed amount.
        try:
            return service.quote_position_control(user_id, binding['symbol'], 'MARGIN',
                                                  amount=Decimal(binding['amountUsdt']))
        except (ValueError, ExchangeConnectionError, BybitError) as exc:
            raise margin_requests.MarginRequestRefused(str(exc), status=422) from exc

    def idle_refusal(connection) -> str | None:
        # Existing account idle guard, evaluated on the admission transaction's own connection.
        try:
            require_grid_idle(database, user_id, account_id, connection=connection)
        except HTTPException as exc:
            return str(exc.detail)
        return None

    try:
        row = margin_requests.admit_margin_request(database, GridRepository(database), user_id, request_id, binding,
                                                   quote=fresh_quote, idle_refusal=idle_refusal)
    except margin_requests.MarginRequestConflict as exc:
        raise HTTPException(status_code=409, detail=margin_requests.CONFLICT_TEXT) from exc
    except margin_requests.MarginRequestRefused as exc:
        return _refused_margin_add(database, user_id, request_id, binding,
                                   HTTPException(status_code=exc.status, detail=exc.detail))
    return margin_requests.margin_request_result(row)


@router.get('/grid/multi/margin/requests/{request_id}')
def grid_margin_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # read-only lookup of the original Demo ADD_MARGIN; never enqueues, quotes or opens a native client.
    user_id = str(user['id'])
    account_id = _demo_margin_account(request, user_id)
    row = margin_requests.find_request(request.app.state.database, user_id, account_id, str(request_id))
    if not row:
        raise HTTPException(status_code=404, detail=margin_requests.NOT_FOUND_TEXT)
    return margin_requests.margin_request_result(row)


@router.post('/grid/multi/margin/requests/{request_id}/seal')
def seal_grid_margin_request(
    request_id: UUID, payload: GridMarginAddRequest, request: Request, user: CurrentUser,
) -> dict:
    # explicit user action after an unconfirmed send. Returns the original command when it exists
    # (an admitted transfer is never cancelled, no native call); otherwise reserves the identity as SEALED.
    user_id = str(user['id'])
    account_id = _demo_margin_account(request, user_id)
    if payload.request_id is None or payload.request_id != request_id:
        raise HTTPException(status_code=409, detail=margin_requests.CONTEXT_TEXT)
    binding = _margin_binding(account_id, payload, check_amount=False)
    try:
        row = margin_requests.seal_margin_request(request.app.state.database, user_id, str(request_id), binding)
    except margin_requests.MarginRequestConflict as exc:
        raise HTTPException(status_code=409, detail=margin_requests.CONFLICT_TEXT) from exc
    except margin_requests.MarginRequestRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    return margin_requests.margin_request_result(row)


@router.post("/grid/multi/add-position-margin", status_code=status.HTTP_202_ACCEPTED)
def add_grid_position_margin(
    payload: GridMarginAddRequest, request: Request, user: CurrentUser,
) -> dict:
    if getattr(payload, 'request_id', None) is not None:
        # Demo: durable identity bound to exactly one ADD_MARGIN command.
        return _confirmed_margin_add(payload, request, user)
    # Legacy (no identity) path: same idle -> validation -> active run -> quote -> enqueue order as before
    # (the idle check was previously a route dependency, i.e. ran first).
    _require_grid_operation_idle(request, user)
    if payload.action != "MARGIN" or payload.amount_usdt is None:
        raise HTTPException(status_code=422, detail="Incorrect command to add margin.")
    user_id = str(user["id"])
    grids, run = _active_grid_or_409(request, user_id)
    if run.get('trading_mode') == 'DEMO':
        # New Demo transfers require the identity protocol; no anonymous Demo fallback.
        raise HTTPException(status_code=409, detail=margin_requests.LEGACY_DEMO_TEXT)
    symbol = payload.symbol.strip().upper()
    try:
        quote = _multi_grid_service(request).quote_position_control(
            user_id, symbol, "MARGIN", amount=payload.amount_usdt,
        )
    except (ValueError, ExchangeConnectionError, BybitError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    command_id = grids.enqueue(
        user_id, str(run["id"]), "ADD_MARGIN", symbol=symbol,
        amount_usdt=quote["amountUsdt"],
    )
    return {"ok": True, "symbol": symbol, "commandId": command_id}


def _demo_protection_account(request: Request, user_id: str) -> str:
    account_id = _grid_account_id(request, user_id)
    account = ProfileRepository(request.app.state.database).exchange_connection(user_id, account_id) if account_id else None
    if not account or account['trading_mode'] != 'DEMO':
        raise HTTPException(status_code=409, detail='Checking a TP/SL change is available only on the selected Demo account.')
    return account_id


def _protection_request_result(row: dict) -> dict:
    # Exact proof of the bound identity: the client accepts a result only when requestId, account,
    # run, coin, generation, changed values AND reviewed current values all equal its stored original.
    # nativeOutcome (admitted command in ERROR only): NOT_SENT = durable proof the native engine was never
    # entered (safe terminal); UNCONFIRMED = it may have reached the exchange (kept, never a release).
    # protectionHold: the server refuses new TP/SL intents and new Demo exposure for this coin on this Demo
    # account because of it (any run/generation/strategy). It is persistent: the end of the original's run
    # (STOPPED/ERROR/...) is NOT proof that the request cannot arrive later, so run status never lifts it.
    # Only the original itself resolves it (DONE, or explicit NOT_SENT -> nativeOutcome != UNCONFIRMED).
    saved = GridRepository.protection_binding_of(row) or {}
    disposition = GridRepository.protection_disposition_of(row)
    native_outcome = GridRepository.protection_native_outcome(row)
    hold = native_outcome == GridRepository.PROTECTION_NATIVE_UNCONFIRMED
    return dict(ok=True, action='UPDATE_PROTECTION', commandId=row['id'], status=row['status'],
                nativeOutcome=native_outcome, protectionHold=hold,
                error=row.get('error_text'), symbol=row.get('symbol'),
                requestId=str(row['protection_request_id']) if row.get('protection_request_id') else None,
                accountId=saved.get('accountId'),
                runId=str(row['run_id']) if row.get('run_id') else None,
                cycleGeneration=saved.get('cycleGeneration'), changes=saved.get('changes'),
                reviewedCurrent=saved.get('reviewedCurrent'),
                sealed=disposition is not None, disposition=disposition, runStatus=row.get('run_status'))


def _protection_binding(account_id: str, payload: GridProtectionUpdateRequest) -> dict:
    if payload.action != 'PROTECTION' or (payload.take_profit is None and payload.stop_loss is None):
        raise HTTPException(status_code=422, detail='Invalid TP/SL change command.')
    if payload.run_id is None or payload.cycle_generation is None or payload.reviewed_current is None:
        raise HTTPException(status_code=409, detail='Review the TP/SL again: the cycle and the current protection are not confirmed.')
    reviewed = payload.reviewed_current.model_dump(by_alias=True)
    try:
        return GridRepository.protection_request_binding(
            account_id, str(payload.run_id), payload.symbol.strip().upper(), str(payload.cycle_generation),
            {'takeProfit': payload.take_profit, 'stopLoss': payload.stop_loss}, reviewed)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/grid/multi/protection/requests/{request_id}')
def grid_protection_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # read-only lookup of the original Demo TP/SL request; never enqueues,
    # never quotes, never opens a native client. Works after the run became terminal.
    user_id = str(user['id'])
    account_id = _demo_protection_account(request, user_id)
    row = GridRepository(request.app.state.database).protection_request(user_id, account_id, str(request_id))
    if not row:
        raise HTTPException(status_code=404, detail='The TP/SL change has not been found yet. It was not sent again.')
    return _protection_request_result(row)


@router.post('/grid/multi/protection/requests/{request_id}/seal')
def seal_grid_protection_request(
    request_id: UUID, payload: GridProtectionUpdateRequest, request: Request, user: CurrentUser,
) -> dict:
    # explicit user action after an unconfirmed send. Returns the original
    # command when it exists; otherwise reserves the identity as not applied. No quote,
    # no enqueue for the worker, no native client.
    user_id = str(user['id'])
    account_id = _demo_protection_account(request, user_id)
    if payload.request_id is None or payload.request_id != request_id:
        raise HTTPException(status_code=409, detail='Review the TP/SL again: the original change is not confirmed.')
    binding = _protection_binding(account_id, payload)
    try:
        row = GridRepository(request.app.state.database).seal_protection_request(user_id, str(request_id), binding)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _protection_request_result(row)


_PROTECTION_CONFLICT_TEXT = 'This TP/SL change is already bound to other values. Review the TP/SL again.'
_PROTECTION_DRIFT_TEXT = 'The position protection changed after the review. Review the TP/SL again.'


def _refused_protection_update(grids: GridRepository, user_id: str, request_id: str, binding: dict,
                               refusal: HTTPException) -> dict:
    """A Demo identity refused before admission gets a durable exact-ID NOT_ACCEPTED tombstone, so the
    client resolves it only through the read-only lookup (never from the HTTP status) and a late copy
    can never be admitted. Same status/detail as before for the refusal itself."""
    try:
        row = grids.refuse_protection_request(user_id, request_id, binding, str(refusal.detail))
    except ProtectionRequestConflict as exc:
        raise HTTPException(status_code=409, detail=_PROTECTION_CONFLICT_TEXT) from exc
    except ValueError:
        raise refusal  # no Demo run for this account: the identity can never be admitted either
    if GridRepository.protection_disposition_of(row) is None:
        return _protection_request_result(row)  # a concurrent copy of the SAME identity was admitted
    raise refusal


def _confirmed_protection_update(payload: GridProtectionUpdateRequest, request: Request, user: dict) -> dict:
    user_id = str(user['id'])
    account_id = _demo_protection_account(request, user_id)
    binding = _protection_binding(account_id, payload)
    database = request.app.state.database
    grids = GridRepository(database)
    request_id = str(payload.request_id)
    existing = grids.protection_request_owner(user_id, request_id)
    if existing:
        # Replay of the original identity: original proof/status (also a tombstone), before idle/quote/
        # active-run checks, so it also answers after the run changed or ended. Never a second command.
        if existing['command'] != 'UPDATE_PROTECTION' or GridRepository.protection_binding_of(existing) != binding:
            raise HTTPException(status_code=409, detail=_PROTECTION_CONFLICT_TEXT)
        return _protection_request_result(existing)
    try:
        _require_grid_operation_idle(request, user)
    except HTTPException as refusal:
        return _refused_protection_update(grids, user_id, request_id, binding, refusal)
    symbol = binding['symbol']
    try:
        # Shared run advisory lock (the worker needs it to execute ANY command of this run, and other
        # Demo TP/SL admissions wait for it) is held from before the fresh quote until the admission
        # commits: no competing change can complete between "fresh quote = reviewed" and admission.
        with database.connect() as run_lock:
            wait_grid_run_lock(run_lock, binding['runId'])
            try:
                quote = _multi_grid_service(request).quote_position_control(
                    user_id, symbol, 'PROTECTION',
                    take_profit=payload.take_profit, stop_loss=payload.stop_loss,
                )
            except (ValueError, ExchangeConnectionError, BybitError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            current = quote.get('current') or {}
            try:
                fresh_current = dict(takeProfit=GridRepository.protection_current_text(current.get('takeProfit')),
                                     stopLoss=GridRepository.protection_current_text(current.get('stopLoss')))
                fresh_changes = {key: GridRepository.protection_price_text(value)
                                 for key, value in sorted((quote.get('changes') or {}).items()) if value is not None}
            except (ValueError, ArithmeticError) as exc:
                raise HTTPException(status_code=409, detail=_PROTECTION_DRIFT_TEXT) from exc
            if fresh_current != binding['reviewedCurrent'] or fresh_changes != binding['changes']:
                # The reviewed quote is no longer the one that would be applied: safe block.
                raise HTTPException(status_code=409, detail=_PROTECTION_DRIFT_TEXT)
            try:
                row = grids.enqueue_protection_request(
                    user_id, request_id, binding,
                    take_profit=quote['changes'].get('takeProfit'), stop_loss=quote['changes'].get('stopLoss'),
                )
            except ProtectionRequestConflict as exc:
                raise HTTPException(status_code=409, detail=_PROTECTION_CONFLICT_TEXT) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProtectionRequestConflict as exc:
        raise HTTPException(status_code=409, detail=_PROTECTION_CONFLICT_TEXT) from exc
    except ValueError as exc:  # run lock not obtained (existing wait_grid_run_lock bound)
        return _refused_protection_update(grids, user_id, request_id, binding,
                                          HTTPException(status_code=409, detail=str(exc)))
    except HTTPException as refusal:
        if refusal.detail == _PROTECTION_CONFLICT_TEXT:
            raise
        return _refused_protection_update(grids, user_id, request_id, binding, refusal)
    return _protection_request_result(row)


@router.post("/grid/multi/update-position-protection", status_code=status.HTTP_202_ACCEPTED)
def update_grid_position_protection(
    payload: GridProtectionUpdateRequest, request: Request, user: CurrentUser,
) -> dict:
    if payload.request_id is not None:
        # Demo: durable identity bound to exactly one UPDATE_PROTECTION command.
        return _confirmed_protection_update(payload, request, user)
    # Legacy (no identity) path: same idle -> validation -> active run -> quote -> enqueue
    # order as before (the idle check was previously a route dependency, i.e. ran first).
    _require_grid_operation_idle(request, user)
    if payload.action != "PROTECTION" or (
        payload.take_profit is None and payload.stop_loss is None
    ):
        raise HTTPException(status_code=422, detail="Invalid TP/SL change command.")
    user_id = str(user["id"])
    grids, run = _active_grid_or_409(request, user_id)
    if run.get('trading_mode') == 'DEMO':
        # New Demo writes require the identity protocol; no anonymous Demo fallback.
        raise HTTPException(status_code=409, detail='Reload the page before changing TP/SL on Demo: operation confirmation is required.')
    symbol = payload.symbol.strip().upper()
    try:
        quote = _multi_grid_service(request).quote_position_control(
            user_id, symbol, "PROTECTION",
            take_profit=payload.take_profit, stop_loss=payload.stop_loss,
        )
    except (ValueError, ExchangeConnectionError, BybitError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    command_id = grids.enqueue(
        user_id, str(run["id"]), "UPDATE_PROTECTION", symbol=symbol,
        take_profit=quote["changes"].get("takeProfit"),
        stop_loss=quote["changes"].get("stopLoss"),
    )
    return {"ok": True, "symbol": symbol, "commandId": command_id}


@router.get("/grid/multi/commands/{command_id}")
def multi_grid_command_status(
    command_id: int, request: Request, user: CurrentUser,
) -> dict:
    row = GridRepository(request.app.state.database).command_for_user(
        str(user["id"]), command_id,
    )
    if not row or row["command"] not in {
        "ADD_MARGIN", "UPDATE_PROTECTION", "STOP_AFTER_CYCLE", "RESUME_CYCLES",
        "PAUSE_BUYS", "RESUME_BUYS",
        "STOP_ALL", "KEEP_POSITION", "STOP_SYMBOL", "CLOSE_POSITION", "RESTART_SYMBOL",
    }:
        raise HTTPException(status_code=404, detail="Grid command not found.")
    return {
        "commandId": row["id"],
        "action": row["command"],
        "status": row["status"],
        "error": row.get("error_text"),
        "symbol": row.get("symbol"),
    }


@router.get("/profile/connections/openai")
def get_openai_connection(request: Request, user: CurrentUser) -> dict:
    row = _scoped_profiles(request).openai_connection(str(user["id"]))
    if not row:
        return {"configured": False}
    key = request.app.state.security.decrypt(row["api_key_ciphertext"])
    return {
        "configured": bool(key),
        "baseUrl": row["base_url"],
        "apiKeyMasked": masked_secret(key),
        "modelId": row["model_id"],
        "decisionTimeoutSec": row["decision_timeout_sec"],
        "maxOutputTokens": row["max_output_tokens"],
        "reasoningEffort": row["reasoning_effort"],
        "verifiedAt": row["verified_at"].isoformat() if row["verified_at"] else None,
        "verificationStatus": row["verification_status"],
    }


@router.put("/profile/connections/openai")
def save_openai_connection(
    payload: AiConnectionRequest,
    request: Request,
    user: CurrentUser,
) -> dict:
    if not _valid_http_url(payload.base_url):
        raise HTTPException(status_code=422, detail="Base URL must be an HTTP or HTTPS URL")
    if not payload.model_id.strip():
        raise HTTPException(status_code=422, detail="Model ID is required")
    profiles = _scoped_profiles(request)
    existing = profiles.openai_connection(str(user["id"]))
    key = payload.api_key.strip()
    if not existing and not key:
        raise HTTPException(status_code=422, detail="API key is required for the first save")
    profiles.save_openai_connection(
        str(user["id"]),
        {
            "base_url": payload.base_url.strip().rstrip("/"),
            "api_key_ciphertext": request.app.state.security.encrypt(key) if key else None,
            "model_id": payload.model_id.strip(),
            "decision_timeout_sec": payload.decision_timeout_sec,
            "max_output_tokens": payload.max_output_tokens,
            "reasoning_effort": payload.reasoning_effort,
        },
    )
    return get_openai_connection(request, user)


@router.get("/admin/users")
def list_users(
    request: Request,
    _: AdminUser,
    search: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, alias="pageSize", ge=1, le=100),
) -> dict:
    rows, total = UserRepository(request.app.state.database).list(
        search=search,
        page=page,
        page_size=page_size,
    )
    return {
        "items": [
            {"id": str(row["id"]), "email": row["email"], "createdAt": row["created_at"].isoformat()}
            for row in rows
        ],
        "pagination": {
            "page": page,
            "pageSize": page_size,
            "total": total,
            "pages": max(1, math.ceil(total / page_size)),
        },
    }


@router.post("/admin/users", status_code=status.HTTP_201_CREATED)
def create_user(payload: CreateUserRequest, request: Request, _: AdminUser) -> dict:
    problems = validate_password(payload.password)
    if problems:
        raise HTTPException(status_code=422, detail=problems)
    users = UserRepository(request.app.state.database)
    try:
        user = users.create(
            str(payload.email),
            request.app.state.security.hash_password(payload.password),
            role="user",
        )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="A user with this email already exists") from exc
    return {"user": public_user(user)}


@router.post('/grid/multi/margin-return/{action}')
def grid_margin_return_action(action: str, payload: dict, request: Request, user: CurrentUser) -> dict | None:
    from .grid_margin_return_api import handle
    if action not in {'quote','apply','status'}:
        raise HTTPException(status_code=404,detail='Action not found.')
    _,run=_active_grid_or_409(request,str(user['id']))
    try:
        return handle(request,str(user['id']),payload,action,run)
    except (ValueError,BybitError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/grid/multi/order-price/{action}')
def grid_order_price_action(action: str, payload: dict, request: Request, user: CurrentUser) -> dict:
    from .grid_order_price_api import handle
    if action not in {'quote','apply','status'}:raise HTTPException(status_code=404,detail='Action not found.')
    _,run=_active_grid_or_409(request,str(user['id']))
    try:return handle(request,str(user['id']),payload,action,run)
    except (ValueError,BybitError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/grid/multi/order-cancel/{action}')
def grid_order_cancel_action(action: str, payload: dict, request: Request, user: CurrentUser) -> dict:
    from .grid_order_cancel_api import handle
    if action not in {'quote','apply','status','options'}:raise HTTPException(status_code=404,detail='Action not found.')
    _,run=_active_grid_or_409(request,str(user['id']))
    try:return handle(request,str(user['id']),payload,action,run)
    except (ValueError,BybitError,ExchangeConnectionError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc


@router.post('/grid/multi/restore/{action}')
def grid_restoration_action(action: str, payload: dict, request: Request, user: CurrentUser) -> dict:
    from .grid_restoration_api import handle
    if action not in {'inspect', 'quote', 'cancel', 'apply', 'status'}:
        raise HTTPException(status_code=404, detail='Action not found.')
    _, run = _active_grid_or_409(request, str(user['id']))
    try:
        return handle(request, str(user['id']), payload, action, run)
    except (ValueError, BybitError, ExchangeConnectionError, ArithmeticError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

from .calculator_active_api import router as calculator_active_router
router.include_router(calculator_active_router)

from .calculator_snapshot_api import router as calculator_snapshot_router
router.include_router(calculator_snapshot_router)

from .position_partial_close_api import router as position_partial_close_router
router.include_router(position_partial_close_router)


from .models import GridBuyStreakPolicyRequest

_BUY_STREAK_POLICY_DEMO_ONLY_TEXT = 'Checking a save of the BUY pause after purchases without a sale is available only on the selected Demo account.'
_BUY_STREAK_POLICY_IDENTITY_TEXT = 'Reload the page before changing the BUY pause after purchases without a sale on Demo: operation confirmation is required.'
_BUY_STREAK_POLICY_NOT_FOUND_TEXT = 'The save of the setting for pausing BUY after purchases without a sale has not been found yet. It was not sent again.'


def _buy_streak_policy_account(request: Request, user_id: str) -> str:
    return _demo_setting_account(request, user_id, _BUY_STREAK_POLICY_DEMO_ONLY_TEXT)


def _buy_streak_policy_binding(account_id: str, payload: GridBuyStreakPolicyRequest) -> dict:
    if payload.request_id is None or payload.run_id is None:
        raise HTTPException(status_code=409, detail=_BUY_STREAK_POLICY_IDENTITY_TEXT)
    symbol = payload.symbol.strip().upper()
    if not _AUTO_MARGIN_POLICY_SYMBOL.fullmatch(symbol):
        raise HTTPException(status_code=422, detail=DEMO_BUY_STREAK_STALE_TEXT)
    try:
        return buy_streak_binding(account_id, payload.run_id, symbol, payload.cycle_generation,
                                  payload.revision, payload.limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=DEMO_BUY_STREAK_STALE_TEXT) from exc


def _identified_buy_streak_policy(payload: GridBuyStreakPolicyRequest, request: Request, user: dict) -> dict:
    """Demo only: one BUY-streak limit save bound to one request UUID (same shared protocol as
). Inside ONE identity-serialized transaction: stored original replay first (also while
    the account is busy), then the existing account idle guard, then the UNCHANGED save on the same connection
    (5s lock_timeout, existing run advisory lock, run -> coin admission, generation/revision check,
    same UPDATE + one CONFIG event) and the APPLIED proof. A known refusal commits a REFUSED proof before the
    409. The legacy route never called the Live-entry guard for this setting; none is added. No native call."""
    user_id = str(user['id'])
    account_id = _buy_streak_policy_account(request, user_id)
    binding = _buy_streak_policy_binding(account_id, payload)
    return _identified_setting_save(
        request, user_id, payload.request_id, binding, admit=admit_demo_buy_streak_policy,
        current_of=current_buy_streak_policy_of, result_of=buy_streak_request_result,
        conflict_text=BUY_STREAK_POLICY_CONFLICT_TEXT)


@router.get('/grid/multi/buy-streak-policy/requests/{request_id}')
def grid_buy_streak_policy_request_status(request_id: UUID, request: Request, user: CurrentUser) -> dict:
    # read-only lookup of the original Demo BUY-streak setting save (see _setting_request_status).
    # Independent of the active run/status/busy; 404 is NOT proof that the original was not sent.
    return _setting_request_status(
        request, user, request_id, account_of=_buy_streak_policy_account, find=find_demo_buy_streak_policy_request,
        current_of=current_buy_streak_policy_of, result_of=buy_streak_request_result,
        not_found_text=_BUY_STREAK_POLICY_NOT_FOUND_TEXT)


@router.post('/grid/multi/buy-streak-policy/requests/{request_id}/seal')
def seal_grid_buy_streak_policy_request(
    request_id: UUID, payload: GridBuyStreakPolicyRequest, request: Request, user: CurrentUser,
) -> dict:
    # explicit user seal of a never-admitted original; an APPLIED original is returned unchanged.
    return _seal_setting_request(
        request, user, request_id, payload, account_of=_buy_streak_policy_account,
        binding_of=_buy_streak_policy_binding, seal=seal_demo_buy_streak_policy,
        current_of=current_buy_streak_policy_of, result_of=buy_streak_request_result,
        identity_text=_BUY_STREAK_POLICY_IDENTITY_TEXT, conflict_text=BUY_STREAK_POLICY_CONFLICT_TEXT)


@router.put("/grid/multi/buy-streak-policy")
def set_grid_buy_streak_policy(payload: GridBuyStreakPolicyRequest, request: Request, user: CurrentUser) -> dict:
    # the existing account idle guard is applied explicitly here instead of as a route dependency
    # (same pattern as the other setting saves), so an identified Demo save can replay its original while the
    # account is busy and be refused DURABLY inside its identity-serialized admission. Every other request runs
    # the SAME `_require_grid_operation_idle` FIRST, as the former dependency did (anonymous Demo, Live/legacy,
    # identity on a non-Demo account). Body validation now precedes that guard (both refuse without writing).
    user_id = str(user['id'])
    identified = payload.request_id is not None or payload.run_id is not None
    if identified and _demo_setting_selected(request, user_id):
        return _identified_buy_streak_policy(payload, request, user)
    _require_grid_operation_idle(request, user)
    if identified:
        # Not a selected Demo account: the explicit Demo-only refusal, nothing written.
        return _identified_buy_streak_policy(payload, request, user)
    _, run = _active_grid_or_409(request, user_id)
    with request.app.state.database.connect() as db:
        demo = is_demo_run(db, run['id'])
    if demo:
        # a new Demo save requires the identity protocol (explicit safe block, nothing written); no
        # anonymous Demo fallback. The admission runs inside that protocol.
        raise HTTPException(status_code=409, detail=_BUY_STREAK_POLICY_IDENTITY_TEXT)
    from .grid_buy_streak import save_policy
    try:
        # the authenticated user and the SELECTED account (None when not selected) fence the Demo
        # run -> coin admission inside the save transaction; the active run read above is not authoritative.
        # Live/legacy runs: the helper skips that admission (unchanged behavior). DemoSettingRefused is a
        # ValueError -> the existing 409 mapping.
        return save_policy(request.app.state.database, run, payload,
                           user_id=user_id, account_id=_grid_account_id(request, user_id))
    except ValueError as exc:
        raise HTTPException(status_code=409,detail=str(exc)) from exc


def _neutral_account(request,user):
    account_id=_grid_account_id(request,str(user['id']))
    if not account_id:raise HTTPException(status_code=422,detail='Select a Bybit or Binance account.')
    account=_scoped_profiles(request).exchange_connection(str(user['id']),account_id)
    from .grid_neutral import allowed
    try:allowed(account)
    except ValueError as exc:raise HTTPException(status_code=409,detail=str(exc)) from exc
    return account


@router.get('/grid/neutral')
def get_neutral_grid(request: Request,user: CurrentUser):
    from .grid_neutral import get_state
    account = _neutral_account(request,user)
    state = get_state(request.app.state.database,account)
    if account['exchange'] == 'BINANCE' and state['runs']:
        facts = {}
        try:
            service = _dashboard_service(request)
            connection,key,secret = service._connection(str(user['id']),str(account['id']))
            with service._client(connection,key,secret) as client:
                facts = client.grid_margin_facts([item['run']['symbol'] for item in state['runs']])
        except (BybitError, ValueError, ArithmeticError, ExchangeConnectionError):
            pass
        for item in state['runs']:
            run = item['run']
            fact = facts.get(run['symbol'])
            signed = run.get('snapshot', {}).get('signedQuantity')
            if fact and signed is not None and Decimal(fact['positionAmt']) == Decimal(str(signed)):
                run['marginFacts'] = fact
            else:
                run['marginFacts'] = {'status': 'UNCONFIRMED'}
    return state


@router.post('/grid/neutral/native-tp/{action}')
def retained_native_tp_action(action: str, payload: dict, request: Request, user: CurrentUser):
    from . import grid_retained_tp as native_tp
    from .grid_worker import GridWorker
    if action not in {'quote','apply','status'}:raise HTTPException(status_code=404,detail='Unknown TP action.')
    account=_neutral_account(request,user)
    worker=GridWorker(request.app.state.config)
    if action=='apply' and not GridRepository(worker.database).worker_online():
        raise HTTPException(status_code=409,detail='The position-management service is unavailable. Restore it first.')
    try:
        run_id=UUID(str(payload.get('runId')))
        with worker.database.connect() as guard:
            guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run_id),))
            with worker.database.connect() as db:
                run=db.execute('SELECT * FROM neutral_grid_runs WHERE id=%s AND user_id=%s AND exchange_connection_id=%s',
                    (run_id,user['id'],account['id'])).fetchone()
                if not run:raise ValueError('The grid was not found on the selected account.')
                edit=None
                if payload.get('editId'):
                    edit=db.execute('SELECT * FROM neutral_grid_tp_edits WHERE id=%s AND run_id=%s',
                        (UUID(str(payload['editId'])),run_id)).fetchone()
                    if not edit:raise ValueError('TP calculation not found.')
            if action=='status' and edit:return native_tp.status(worker,run,edit['id'])
            with worker._client(str(user['id']),connection_id=str(account['id'])) as client:
                if action=='quote':return native_tp.quote(worker,client,run,payload.get('price'),payload.get('takeProfitPct'))
                if action=='apply' and edit:return native_tp.apply(worker,client,run,edit)
            raise ValueError('First calculate TP.')
    except (ValueError,ArithmeticError) as exc:
        raise HTTPException(status_code=409,detail=str(exc)) from exc
    except BybitError as exc:
        raise HTTPException(status_code=502,detail=str(exc)) from exc


@router.get('/grid/neutral/economics/{run_id}')
def get_neutral_economics(run_id: UUID, request: Request, user: CurrentUser):
    return _read_neutral_economics(run_id, request, user)


@router.get('/grid/neutral/close-quote/{run_id}')
def get_neutral_close_quote(run_id: UUID, request: Request, user: CurrentUser):
    return _read_neutral_economics(run_id, request, user, close_quote=True)


def _read_neutral_economics(run_id, request, user, *, close_quote=False):
    from .grid_neutral_economics import neutral_economics_inputs, neutral_market_close_quote, neutral_working_economics
    account = _neutral_account(request, user)
    database = request.app.state.database
    inputs = neutral_economics_inputs(database, account, run_id)
    if inputs is None:
        raise HTTPException(status_code=404, detail='Neutral grid not found on the selected account.')
    run, orders = inputs
    identity = {'runId': str(run_id)}
    allowed_states = {'RUNNING', 'POSITION_ONLY', 'ERROR'} if close_quote else {'RUNNING', 'STOPPING', 'POSITION_ONLY'}
    if close_quote and run['grid_type'] == 'SHORT':
        allowed_states.update({'STARTING', 'STOPPING'})
    if run['status'] not in allowed_states:
        return {**identity, 'status': 'UNCONFIRMED', 'message': 'We are waiting for the grid status to be verified.'}
    service = _dashboard_service(request)
    try:
        scope = Scope(account['exchange'], str(account['id']), str(run_id), run['symbol'], run['short_cycle_number'])
        connection, key, secret = service._connection(str(user['id']), str(account['id']))
        with service._client(connection, key, secret) as client:
            client.assert_neutral_environment(account['trading_mode'])
            result = (neutral_market_close_quote(scope, run, orders, client, account['trading_mode'])
                      if close_quote else neutral_working_economics(scope, run, orders, client))
        if neutral_economics_inputs(database, account, run_id) != inputs:
            raise LedgerError('The grid log changed during reconciliation.')
        return _json_value({**identity, 'status': 'READY', **result})
    except LedgerError as exc:
        return {**identity, 'status': 'UNCONFIRMED', 'message': str(exc)}
    except (*ECONOMICS_READ_ERRORS, ExchangeConnectionError):
        return {**identity, 'status': 'UNCONFIRMED', 'message': 'Exchange history is temporarily unavailable.'}


@router.post('/grid/neutral/margin-return/{action}')
def neutral_grid_margin_return(action: str, payload: dict, request: Request, user: CurrentUser):
    from .grid_margin_return_api import handle
    account = _neutral_account(request, user)
    try:
        run = {'id': str(UUID(payload['neutralRunId'])), 'exchange_connection_id': account['id']}
        return handle(request, str(user['id']), payload, action, run, neutral=True)
    except (ValueError, KeyError, ArithmeticError, BybitError, psycopg.errors.UniqueViolation) as exc:
        raise HTTPException(status_code=422, detail=str(exc).split('\n')[0]) from exc


@router.post('/grid/neutral/{action}')
def neutral_grid_action(action: str,payload: dict,request: Request,user: CurrentUser):
    from . import grid_neutral as neutral
    account=_neutral_account(request,user)
    from .grid_worker import GridWorker
    worker=GridWorker(request.app.state.config)
    try:
        if action=='quote':
            from .grid_neutral_api import NeutralConfig, ShortGridConfig
            grid_type = payload.get('gridType', 'NEUTRAL')
            if grid_type not in ('NEUTRAL', 'SHORT'):
                raise ValueError('Unknown Grid type.')
            schema = ShortGridConfig if grid_type == 'SHORT' else NeutralConfig
            config=schema.model_validate(payload).model_dump(mode='json',by_alias=True)
            if grid_type == 'SHORT':
                config['gridType'] = grid_type
            return neutral.quote(worker,account,config)
        if action=='auto-margin':
            from .grid_neutral_auto_margin import set_policy
            return set_policy(request.app.state.database,account,str(UUID(payload['runId'])),
                              payload['enabled'],payload['revision'])
        if action=='protection':
            from .grid_neutral_api import NeutralProtectionUpdate
            from .grid_neutral_protection import set_policy
            policy = NeutralProtectionUpdate.model_validate(payload)
            return set_policy(request.app.state.database, account, policy, neutral.journal)
        if action=='add-margin':
            from .grid_neutral_api import NeutralMarginRequest
            from .grid_neutral_auto_margin import manual_add
            return manual_add(worker, account, NeutralMarginRequest.model_validate(payload))
        if action=='start':
            _require_live_entry_enabled(account['trading_mode'], bool(account.get('live_trading_enabled')))
            require_grid_idle(request.app.state.database,str(user['id']),str(account['id']))
            if not GridRepository(request.app.state.database).worker_online():
                raise ValueError('The trading command service is unavailable. Neutral Grid was not started.')
            return neutral.start(worker,account,str(UUID(payload['quoteId'])))
        if action in {'stop','keep-position'}:
            return neutral.stop(request.app.state.database,account,str(UUID(payload['runId'])),keep_position=action=='keep-position')
        if action == 'stop-when-flat':
            from .grid_neutral_api import NeutralStopWhenFlatUpdate
            policy = NeutralStopWhenFlatUpdate.model_validate(payload)
            return neutral.set_stop_when_flat(request.app.state.database, account, policy.run_id, policy.enabled)
        if action in {'restart-short', 'stop-after-short-cycle'}:
            from .grid_neutral_api import NeutralStopWhenFlatUpdate
            policy = NeutralStopWhenFlatUpdate.model_validate(payload if action != 'restart-short' else {**payload, 'enabled': True})
            if action == 'restart-short':
                require_grid_idle(request.app.state.database, str(user['id']), str(account['id']))
            return neutral.short_cycle_policy(request.app.state.database, account, policy.run_id,
                                              stop_after=policy.enabled, restart=action == 'restart-short')
        if action == 'short-extra-buy':
            from .grid_neutral_api import NeutralStopWhenFlatUpdate
            from .grid_short_reseed import set_policy
            policy = NeutralStopWhenFlatUpdate.model_validate(payload)
            return set_policy(request.app.state.database, account, policy.run_id, policy.enabled)
        if action == 'short-shift':
            from .grid_neutral_api import NeutralStopWhenFlatUpdate
            policy = NeutralStopWhenFlatUpdate.model_validate(payload)
            return neutral.set_short_shift(request.app.state.database, account, policy.run_id, policy.enabled)
        if action in {'short-sell-pause', 'short-sell-streak'}:
            from .grid_neutral_api import NeutralStopWhenFlatUpdate, ShortStreakUpdate
            from .grid_short_pause import set_policy
            if action == 'short-sell-pause':
                policy = NeutralStopWhenFlatUpdate.model_validate(payload)
                return set_policy(request.app.state.database, account, policy.run_id, paused=policy.enabled)
            policy = ShortStreakUpdate.model_validate(payload)
            return set_policy(request.app.state.database, account, policy.run_id, limit=policy.limit)
        if action == 'short-profit-exit':
            from .grid_neutral_api import ShortProfitExitUpdate
            from .grid_short_profit_exit import set_policy
            return set_policy(request.app.state.database, account, ShortProfitExitUpdate.model_validate(payload))
        if action in {'short-restore-quote', 'short-restore'}:
            from .grid_short_restoration import restore
            run_id = UUID(payload['runId'])
            if action == 'short-restore-quote':
                return restore(worker, account, run_id)
            require_grid_idle(request.app.state.database, str(user['id']), str(account['id']))
            return restore(worker, account, run_id, UUID(payload['quoteId']))
        if action == 'stop-all':
            from .grid_neutral_api import NeutralStopRunsRequest
            targets = NeutralStopRunsRequest.model_validate(payload)
            require_grid_idle(request.app.state.database, str(user['id']), str(account['id']))
            return neutral.stop_runs(request.app.state.database, account, [str(value) for value in targets.run_ids])
        raise ValueError('Neutral Grid action not found.')
    except (ValueError,KeyError,BybitError,psycopg.errors.RaiseException,psycopg.errors.UniqueViolation) as exc:
        from .grid_short import closing_error_detail
        raise HTTPException(status_code=422,detail=closing_error_detail(exc)) from exc

from .market_workspace_api import router as market_workspace_router
router.include_router(market_workspace_router)
