from __future__ import annotations

import hashlib
import logging
import calendar
import threading
from datetime import datetime, timezone
from decimal import Decimal
import hmac
import json
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode

import httpx

from .request_budget import budget_for


class BybitError(RuntimeError):
    """A safe, user-facing failure from the Bybit read API."""

    def __init__(
        self, message: str, *, rejected: bool = False, ret_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.rejected = rejected
        self.ret_code = ret_code
        self.retry_after_seconds = retry_after_seconds
        self.rate_limited = ret_code in {10006, 10018, -1003, -1015} or retry_after_seconds is not None


BYBIT_UNAVAILABLE_MESSAGE = (
    "Could not reach Bybit. Check your network connection and retry."
)
BYBIT_INVALID_RESPONSE_MESSAGE = (
    "Bybit returned an invalid response. Please retry later."
)


def _read_failure(message, response, body=None):
    code = body.get('retCode') if isinstance(body, dict) else None
    code = code if isinstance(code, int) else None
    limited = code in {10006,10018} or response.status_code == 429
    ip_limit = response.status_code == 403 and 'access too frequent' in response.text.lower()
    delay = None
    if limited or ip_limit:
        delay = 600.0 if ip_limit else 2.0
        try:
            delay = max(delay, float(response.headers.get('Retry-After', 0)))
            server_ms = float((body or {}).get('time') or time.time()*1000)
            reset = float(response.headers.get('X-Bapi-Limit-Reset-Timestamp', 0))
            delay = max(delay, (reset-server_ms)/1000)
        except (ValueError,TypeError):
            pass
    try:
        host, path = response.request.url.host, response.request.url.path
    except (RuntimeError, AttributeError):
        host, path = 'unknown', 'unknown'
    logging.getLogger(__name__).warning(
        'Bybit read failed host=%s path=%s http=%s ret_code=%s limit=%s remaining=%s reset_ms=%s retry_s=%s',
        host, path, response.status_code, code,
        response.headers.get('X-Bapi-Limit'), response.headers.get('X-Bapi-Limit-Status'),
        response.headers.get('X-Bapi-Limit-Reset-Timestamp'), delay)
    return BybitError(message + (f' (code {code})' if code is not None else ''),
                      ret_code=code, retry_after_seconds=delay)


ACCOUNT_MARGIN_MODES = {
    "ISOLATED_MARGIN", "REGULAR_MARGIN", "PORTFOLIO_MARGIN",
}
_UNSET = object()
_CLOSED_HISTORY = {}
_CLOSED_HISTORY_LOCK = threading.Lock()
_WEEK_MS = 7 * 24 * 60 * 60 * 1000


def account_margin_mode(account_info: Mapping[str, Any]) -> str:
    """Return the account-wide UTA margin mode from Bybit Account Info."""
    margin_mode = str(account_info.get("marginMode") or "")
    if margin_mode == "PER_SYMBOL" and account_info.get("exchange") == "BINANCE":
        return margin_mode
    if margin_mode not in ACCOUNT_MARGIN_MODES:
        raise BybitError("Bybit did not return supported account margin mode")
    return margin_mode


# Coin settings in the pass memo: only a settings write clears them.
BYBIT_SETTINGS_READS = frozenset({'/v5/market/instruments-info', '/v5/account/fee-rate', '/v5/account/info'})
BYBIT_SETTINGS_WRITES = frozenset({'/v5/position/set-leverage', '/v5/account/set-margin-mode',
                                   '/v5/position/switch-isolated', '/v5/position/switch-mode'})


class BybitClient:
    exchange = "BYBIT"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        api_secret: str,
        timeout_seconds: float,
        recv_window_ms: int,
        client: httpx.Client | None = None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._api_secret = api_secret
        self._recv_window_ms = recv_window_ms
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None
        self._request_budget = budget_for(self._owns_client)
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> BybitClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def wallet_balance(self) -> dict[str, Any]:
        return self._get(
            "/v5/account/wallet-balance",
            {"accountType": "UNIFIED", "coin": "USDT"},
        )

    def api_key_info(self) -> dict[str, Any]:
        return self._get("/v5/user/query-api", {})

    def account_info(self) -> dict[str, Any]:
        return self._get("/v5/account/info", {})

    def set_margin_mode(self, margin_mode: str) -> dict[str, Any]:
        return self._post(
            "/v5/account/set-margin-mode",
            {"setMarginMode": margin_mode},
            operation_name="account setting request",
        )

    def positions(self) -> dict[str, Any]:
        return self._get(
            "/v5/position/list",
            {"category": "linear", "settleCoin": "USDT", "limit": 200},
        )

    def open_orders(self) -> dict[str, Any]:
        return self._paginated_open_orders(
            "/v5/order/realtime",
            {"category": "linear", "settleCoin": "USDT", "openOnly": 0, "limit": 50},
        )

    def strategy_commitment(self, symbols):
        """Native per-symbol funds a strategy already holds:
        Bybit reports only position margin (positionIM) per symbol;
        per-symbol order collateral is not a native fact and is not estimated.
        Symbols without an exact native fact are omitted (caller keeps the
        full budget reserved)."""
        wanted = {s for s in symbols if s}
        if not wanted:
            return {}
        rows = (self.positions().get('list') or [])
        result = {}
        for symbol in wanted:
            matches = [r for r in rows if r.get('symbol') == symbol]
            if not matches:
                result[symbol] = Decimal('0')          # Bybit lists open positions only: flat = 0 held
                continue
            if len(matches) != 1 or str(matches[0].get('positionIdx')) != '0':
                continue
            try:
                value = Decimal(str(matches[0].get('positionIM')))
            except Exception:
                continue
            if value.is_finite() and value >= 0:
                result[symbol] = value
        return result

    def neutral_position(self, symbol):
        return self.position(symbol)

    def neutral_open_orders(self, symbol):
        return self.open_orders_for_symbol(symbol)

    def neutral_positions(self):
        return self.positions()

    def neutral_order_history(self, symbol, order_link_id):
        return self.order_history(symbol,order_link_id=order_link_id)

    def neutral_admission(self, symbol):
        rows=self.position(symbol).get('list') or []
        p=next((r for r in rows if r.get('symbol')==symbol and str(r.get('positionIdx'))=='0'),{})
        mode=self.account_info().get('marginMode')
        return dict(marginMode=mode,leverage=p.get('leverage'),openingAllowed=bool(
            len(rows)==1 and p and mode=='ISOLATED_MARGIN' and p.get('autoAddMargin') in (0,'0')
            and p.get('isReduceOnly') is False),source='BYBIT_ACCOUNT_AND_POSITION')

    def neutral_retryable_rejection(self, error):
        return False

    def neutral_retryable_cancel(self, row):
        return row.get('rejectReason')=='EC_PostOnlyWillTakeLiquidity'

    def assert_neutral_demo(self) -> None:
        if self._base_url != 'https://api-demo.bybit.com':
            raise BybitError('Neutral in this version is allowed only on api-demo.bybit.com.',rejected=True)

    def assert_neutral_environment(self, mode: str) -> None:
        if mode == 'DEMO':
            self.assert_neutral_demo()
        elif mode != 'LIVE' or self._base_url not in {'https://api.bybit.com', 'https://api.bytick.com'}:
            raise BybitError('Bybit did not confirm the address for the selected Neutral mode.', rejected=True)

    def neutral_ticker(self, symbol: str) -> dict[str, Any]:
        return self._public_get("/v5/market/tickers", {"category":"linear", "symbol":symbol})

    def tickers(self) -> dict[str, Any]:
        return self._public_get("/v5/market/tickers", {"category": "linear"})

    def tickers_for_symbols(self, symbols) -> dict[str, Any]:
        symbols=set(symbols)
        return {'list':[row for row in self.tickers().get('list',[]) if row['symbol'] in symbols]} if symbols else {'list':[]}

    def open_orders_for_symbols(self, symbols) -> dict[str, Any]:
        symbols=set(symbols)
        return {'list':[row for row in self.open_orders().get('list',[]) if row['symbol'] in symbols]} if symbols else {'list':[]}

    def closed_pnl(self) -> dict[str, Any]:
        return self._paginated_private_rows(
            "/v5/position/closed-pnl",
            {"category": "linear", "limit": 100},
            identity_keys=("orderId",),
        )

    def closed_pnl_range(self, *, since_ms, until_ms=None, on_progress=None, on_partial=None, symbol=None):
        """Selected updatedTime range over complete seven-day API windows.

        Live Bybit responses filter request times by record creation: a record
        created before midnight can be updated after midnight. Keep the whole
        recent transport window, then filter updatedTime for the UI period.
        This preserves the existing Today PnL recent-window source.
        """
        end = min(self._clock_ms(), until_ms) if until_ms is not None else self._clock_ms()
        if since_ms > end:
            return {"list": [], "historyFrom": since_ms, "historyTo": end,
                    "historyScope": "BYBIT_SELECTED_CLOSED_PNL_RANGE"}
        windows = (end - since_ms) // _WEEK_MS + 1
        rows = {}
        until = end
        for index in range(windows):
            begin = max(0, until - _WEEK_MS + 1)
            page = self._paginated_private_rows(
                "/v5/position/closed-pnl",
                {"category": "linear", "limit": 100, "startTime": begin, "endTime": until,
                 **({"symbol": symbol} if symbol else {})},
                identity_keys=("orderId",),
            )
            selected = []
            for row in page["list"]:
                if not row.get("orderId") or not row.get("symbol") or (symbol and row["symbol"] != symbol):
                    raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                if since_ms <= int(row.get("updatedTime") or 0) <= end:
                    rows[(str(row["symbol"]), str(row["orderId"]))] = row
                    selected.append(row)
            if on_partial: on_partial(selected)
            if on_progress: on_progress(index + 1, windows)
            until = begin - 1
        return {"list": list(rows.values()), "historyFrom": since_ms, "historyTo": end,
                "historyScope": "BYBIT_SELECTED_CLOSED_PNL_RANGE"}

    def closed_pnl_history(self, *, on_progress=None, on_partial=None) -> dict[str, Any]:
        """Load retained account closes, then refresh the full recent API window.

        Bybit documents two years of closed PnL, with at most seven days per
        request. Empty windows are not proof that older history is empty.
        """
        identity = (self._base_url, hashlib.sha256(self._api_key.encode()).hexdigest())
        with _CLOSED_HISTORY_LOCK:
            state = _CLOSED_HISTORY.setdefault(identity, {"lock": threading.Lock(), "rows": {}, "hydrated": False})
        with state["lock"]:
            end = self._clock_ms()
            current = datetime.fromtimestamp(end / 1000, timezone.utc)
            oldest = current.replace(year=current.year - 2, day=min(
                current.day, calendar.monthrange(current.year - 2, current.month)[1]))
            retention_start = int(oldest.timestamp() * 1000)
            start = max(retention_start, end - _WEEK_MS) if state["hydrated"] else retention_start
            windows = (end - start) // _WEEK_MS + 1
            staged = dict(state["rows"])
            until = end
            for index in range(windows):
                begin = max(start, until - _WEEK_MS + 1)
                if not state["hydrated"] and index == windows - 1:
                    # The exchange's retention boundary moves during hydration.
                    # Use a fresh boundary rounded to the next whole second so
                    # request transit does not ask for already-expired history.
                    fresh = datetime.fromtimestamp(self._clock_ms() / 1000, timezone.utc)
                    floor = fresh.replace(year=fresh.year - 2, day=min(
                        fresh.day, calendar.monthrange(fresh.year - 2, fresh.month)[1]))
                    retention_start = (int(floor.timestamp() * 1000) // 1000 + 1) * 1000
                    begin = max(begin, retention_start)
                page = self._paginated_private_rows(
                    "/v5/position/closed-pnl",
                    {"category": "linear", "limit": 100, "startTime": begin, "endTime": until},
                    identity_keys=("orderId",),
                )
                for row in page["list"]:
                    if not row.get("orderId") or not row.get("symbol"):
                        raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                    staged[(str(row["symbol"]), str(row["orderId"]))] = row
                if on_partial:
                    on_partial(page["list"])
                if on_progress:
                    on_progress(index + 1, windows)
                until = begin - 1
            # Publish atomically: a failed window cannot masquerade as complete.
            state["rows"] = staged
            state["hydrated"] = True
            return {"list": list(staged.values()), "historyScope": "BYBIT_AVAILABLE_CLOSED_PNL_HISTORY",
                    "historyFrom": retention_start, "historyTo": end}

    def closed_pnl_for_symbol(self, symbol: str) -> dict[str, Any]:
        return self._paginated_private_rows(
            "/v5/position/closed-pnl",
            {"category": "linear", "symbol": symbol, "limit": 100},
            identity_keys=("orderId",),
        )

    def fee_rate(self, symbol: str) -> dict[str, Any]:
        return self._get(
            "/v5/account/fee-rate",
            {"category": "linear", "symbol": symbol},
        )

    def execution_history(self, symbol: str = "") -> dict[str, Any]:
        params: dict[str, str | int] = {"category": "linear", "limit": 100}
        if symbol:
            params["symbol"] = symbol
        else:
            params["settleCoin"] = "USDT"
        return self._paginated_private_rows("/v5/execution/list", params, identity_keys=("execId",))

    def execution_history_window(self, symbol: str, *, start_ms: int, end_ms: int) -> dict[str, Any]:
        """Complete Trade history in explicit seven-day windows, read only."""
        return self._execution_history_window(symbol, start_ms=start_ms, end_ms=end_ms, exec_type='Trade')

    def liquidation_execution_history_window(self, symbol: str, *, start_ms: int, end_ms: int) -> dict[str, Any]:
        """Actual BustTrade executions, retaining their native event type and fees."""
        return self._execution_history_window(symbol, start_ms=start_ms, end_ms=end_ms, exec_type='BustTrade')

    def _execution_history_window(self, symbol: str, *, start_ms: int, end_ms: int, exec_type: str) -> dict[str, Any]:
        if type(start_ms) is not int or type(end_ms) is not int or not 0 <= start_ms <= end_ms:
            raise BybitError("Invalid Grid execution history interval.")
        current = datetime.fromtimestamp(self._clock_ms() / 1000, timezone.utc)
        oldest = current.replace(year=current.year - 2, day=min(
            current.day, calendar.monthrange(current.year - 2, current.month)[1]))
        if start_ms < int(oldest.timestamp() * 1000) or end_ms > self._clock_ms():
            raise BybitError("Grid interval is outside the available Bybit execution history.")
        combined = {}
        start = start_ms
        while start <= end_ms:
            end = min(end_ms, start + _WEEK_MS - 1)
            result = self._paginated_private_rows("/v5/execution/list", {
                "category": "linear", "symbol": symbol, "execType": exec_type, "limit": 100,
                "startTime": start, "endTime": end}, identity_keys=("execId",))
            for row in result["list"]:
                try:
                    timestamp = int(row["execTime"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE) from exc
                identity = str(row.get("execId") or "")
                if not identity or row.get("symbol") != symbol or not start <= timestamp <= end:
                    raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                if identity in combined and combined[identity] != row:
                    raise BybitError("Conflicting Bybit execution; Grid accounting is not confirmed.")
                combined[identity] = row
            start = end + 1
        return {"list": list(combined.values()), "historyComplete": True,
                "historyFrom": start_ms, "historyTo": end_ms}

    def daily_cash_flows(self, *, since_ms: int) -> dict[str, Any]:
        end_ms = self._clock_ms()
        history = self.transaction_log_window(start_ms=since_ms, end_ms=end_ms, transaction_type='SETTLEMENT')
        if history.get('historyComplete') is not True:
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
        funding = Decimal(0)
        for row in history['list']:
            if row.get('type') != 'SETTLEMENT' or row.get('category') != 'linear' or row.get('currency') != 'USDT':
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            amount = Decimal(str(row['funding']))
            if not amount.is_finite():
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            funding += amount
        return {'list': [], 'dailyCashFlows': {
            'fundingUsdt': str(funding), 'liquidationUsdt': None, 'asOfMs': end_ms,
        }}

    def transaction_log_window(self, *, start_ms: int, end_ms: int, transaction_type: str | None = None) -> dict[str, Any]:
        """Complete UTA linear USDT transaction snapshot, GET only."""
        if type(start_ms) is not int or type(end_ms) is not int or not 0 <= start_ms <= end_ms <= self._clock_ms():
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
        combined = {}
        start = start_ms
        while start <= end_ms:
            end = min(end_ms, start + _WEEK_MS - 1)
            page = self._paginated_private_rows('/v5/account/transaction-log', {
                'accountType': 'UNIFIED', 'category': 'linear', 'currency': 'USDT',
                'startTime': start, 'endTime': end, 'limit': 50,
                **({'type': transaction_type} if transaction_type else {})}, identity_keys=('id',))
            for row in page['list']:
                identity = str(row.get('id') or '')
                if not identity or not start <= int(row['transactionTime']) <= end:
                    raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                if identity in combined and combined[identity] != row:
                    raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                combined[identity] = row
            start = end + 1
        return {'list': list(combined.values()), 'historyComplete': True}

    def position(self, symbol: str) -> dict[str, Any]:
        return self._get(
            "/v5/position/list",
            {"category": "linear", "symbol": symbol},
        )

    def is_full_position_protection(self, row: dict[str, Any]) -> bool:
        """Bybit Full TP/SL is position-bound and has no custom client ID."""
        return (row.get('stopOrderType') in {'TakeProfit', 'StopLoss'}
                and row.get('tpslMode') == 'Full'
                and row.get('closeOnTrigger') is True
                and row.get('positionIdx') == 0
                and row.get('orderType') == 'Market')

    def open_orders_for_symbol(self, symbol: str) -> dict[str, Any]:
        return self._paginated_open_orders(
            "/v5/order/realtime",
            {"category": "linear", "symbol": symbol, "openOnly": 0, "limit": 50},
        )

    def _paginated_open_orders(
        self, path: str, params: Mapping[str, str | int],
    ) -> dict[str, Any]:
        """Return the complete open-order snapshot, not only Bybit's first page."""
        return self._paginated_private_rows(
            path, params, identity_keys=("orderId", "orderLinkId"),
        )

    def _paginated_private_rows(
        self, path: str, params: Mapping[str, str | int], *,
        identity_keys: tuple[str, ...],
    ) -> dict[str, Any]:
        """Follow every private-list cursor and de-duplicate exact identities."""
        page = self._get(path, params)
        rows = page.get("list")
        if not isinstance(rows, list):
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
        combined: list[dict[str, Any]] = []
        seen_orders: set[str] = set()
        execution_rows: dict[str, dict] = {}
        seen_cursors: set[str] = set()

        while True:
            for row in rows:
                if not isinstance(row, dict):
                    raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                identity = str(next(
                    (row.get(key) for key in identity_keys if row.get(key)), "",
                ))
                if identity and identity in seen_orders:
                    if path in {"/v5/execution/list", "/v5/account/transaction-log"} and execution_rows.get(identity) != row:
                        raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                    continue
                if identity:
                    seen_orders.add(identity)
                    if path in {"/v5/execution/list", "/v5/account/transaction-log"}:
                        execution_rows[identity] = row
                combined.append(row)

            cursor = str(page.get("nextPageCursor") or "")
            if not cursor:
                result = dict(page)
                result["list"] = combined
                result["nextPageCursor"] = ""
                return result
            if cursor in seen_cursors:
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            seen_cursors.add(cursor)
            next_params = dict(params)
            next_params["cursor"] = cursor
            page = self._get(path, next_params)
            rows = page.get("list")
            if not isinstance(rows, list):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)

    def instrument_info(self, symbol: str) -> dict[str, Any]:
        """Read the public tick-size contract used to price live Grid exits."""
        return self._public_get(
            "/v5/market/instruments-info",
            {"category": "linear", "symbol": symbol},
        )

    def risk_limits(self, symbol: str) -> dict[str, Any]:
        """Complete native linear risk tiers; read-only, no risk-setting writes."""
        rows=[];cursor='';seen=set()
        while True:
            params={"category":"linear","symbol":symbol}
            if cursor:params['cursor']=cursor
            result=self._public_get('/v5/market/risk-limit',params)
            page=result.get('list')
            if not isinstance(page,list) or any(r.get('symbol')!=symbol for r in page):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            rows.extend(page)
            cursor=result.get('nextPageCursor') or ''
            if not cursor:break
            if cursor in seen:raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            seen.add(cursor)
        if not rows or len({str(r['id']) for r in rows})!=len(rows):
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
        return {'list':rows}

    def orderbook(self, symbol: str, limit: int = 1) -> dict[str, Any]:
        return self._public_get(
            "/v5/market/orderbook",
            {"category": "linear", "symbol": symbol, "limit": limit},
        )

    def order_history(self, symbol: str, order_link_id: str = "") -> dict[str, Any]:
        params: dict[str, str | int] = {"category": "linear", "symbol": symbol, "limit": 50}
        if order_link_id:
            params["orderLinkId"] = order_link_id
        return self._paginated_private_rows(
            "/v5/order/history", params, identity_keys=("orderId",),
        )

    def liquidation_orders(self, symbol: str, *, start_ms: int) -> dict[str, Any]:
        """Read exact liquidation order identities across all cycle windows."""
        end_ms = self._clock_ms()
        if type(start_ms) is not int or not 0 <= start_ms <= end_ms:
            raise BybitError("Invalid Grid liquidation check interval.")
        rows = {}
        while start_ms <= end_ms:
            until = min(end_ms, start_ms + _WEEK_MS - 1)
            page = self._paginated_private_rows("/v5/order/history", {
                "category": "linear", "symbol": symbol, "limit": 50,
                "startTime": start_ms, "endTime": until}, identity_keys=("orderId",))
            for row in page["list"]:
                if row.get("createType") in {"CreateByLiq", "CreateByTakeOver_PassThrough"}:
                    identity = str(row.get("orderId") or "")
                    if not identity or row.get("symbol") != symbol:
                        raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                    if identity in rows and rows[identity] != row:
                        raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
                    rows[identity] = row
            start_ms = until + 1
        return {"list": list(rows.values()), "historyComplete": True}

    def set_leverage(self, symbol: str, leverage: str) -> dict[str, Any]:
        return self._post("/v5/position/set-leverage", {
            "category": "linear", "symbol": symbol,
            "buyLeverage": leverage, "sellLeverage": leverage,
        }, accepted_ret_codes=frozenset({110043}))

    def place_order(
        self, *, symbol: str, side: str, order_type: str, quantity: str,
        order_link_id: str, price: str | None = None, time_in_force: str | None = None,
        reduce_only: bool = False, take_profit: str | None = None,
        stop_loss: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "category": "linear", "symbol": symbol, "side": side,
            "orderType": order_type, "qty": quantity, "orderLinkId": order_link_id,
            "positionIdx": 0, "reduceOnly": reduce_only,
        }
        if price is not None:
            payload["price"] = price
        if time_in_force is not None:
            payload["timeInForce"] = time_in_force
        if take_profit is not None or stop_loss is not None:
            payload["tpslMode"] = "Full"
            if take_profit is not None:
                payload["takeProfit"] = take_profit
                payload["tpOrderType"] = "Market"
            if stop_loss is not None:
                payload["stopLoss"] = stop_loss
                payload["slOrderType"] = "Market"
        return self._post("/v5/order/create", payload)

    BATCH_LIMIT = 10  # Bybit allows 20 linear orders per batch; 10 keeps a margin

    def place_orders_batch(self, symbol: str, orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """grid cells go out in packs, the same mechanism as Binance
        (POST /v5/order/create-batch). Same contract as BinanceFuturesClient.place_orders_batch:
        one result per item in request order; a lost/unclear answer raises and the caller
        checks every order of the pack by its own link id, never resending blindly."""
        if not 1 <= len(orders) <= self.BATCH_LIMIT:
            raise ValueError(f'Bybit batch: 1 to {self.BATCH_LIMIT} orders.')
        request = [{"symbol": symbol, "side": o["side"], "orderType": "Limit", "qty": str(o["quantity"]),
                    "price": str(o["price"]), "timeInForce": "PostOnly", "orderLinkId": o["order_link_id"],
                    "positionIdx": 0, "reduceOnly": bool(o["reduce_only"])} for o in orders]
        body = self._post("/v5/order/create-batch", {"category": "linear", "request": request},
                          operation_name="batch order request", full_body=True)
        rows = (body.get("result") or {}).get("list")
        codes = (body.get("retExtInfo") or {}).get("list")
        if not isinstance(rows, list) or not isinstance(codes, list) or len(rows) != len(orders) or len(codes) != len(orders):
            raise BybitError("Bybit returned an incomplete batch answer; every order is checked.", rejected=False)
        results = []
        for order, row, info in zip(orders, rows, codes):
            code = (info or {}).get("code") if isinstance(info, dict) else None
            if code == 0 and isinstance(row, dict) and row.get("orderId"):
                if str(row.get("orderLinkId")) != order["order_link_id"]:
                    raise BybitError("Bybit batch answer does not match the orders; every order is checked.", rejected=False)
                results.append({"orderId": str(row["orderId"]), "orderLinkId": order["order_link_id"]})
            else:
                results.append({"error": str((info or {}).get("msg") if isinstance(info, dict) else info), "code": code,
                                # same rule as single orders: server-side/duplicate codes do not prove non-execution
                                "rejected": isinstance(code, int) and code not in {0, 10000, 10016, 10014, 110072, 10006, 10018}})
        return results

    def place_grid_entry(self, **kwargs) -> dict[str, Any]:
        if kwargs.get('order_type') != 'Limit' or kwargs.get('time_in_force') != 'PostOnly':
            raise BybitError('A deferred entry requires Limit PostOnly.', rejected=True)
        return self.place_order(**kwargs)

    def cancel_order(self, symbol: str, *, order_id: str = "", order_link_id: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {"category": "linear", "symbol": symbol}
        if order_id:
            payload["orderId"] = order_id
        if order_link_id:
            payload["orderLinkId"] = order_link_id
        return self._post("/v5/order/cancel", payload)

    def amend_order(self, symbol: str, *, order_id: str, price: str) -> dict[str, Any]:
        return self._post("/v5/order/amend", {
            "category": "linear", "symbol": symbol,
            "orderId": order_id, "price": price,
        })

    def cancel_all_orders(self, symbol: str) -> dict[str, Any]:
        return self._post("/v5/order/cancel-all", {"category": "linear", "symbol": symbol})

    def set_trading_stop(
        self, symbol: str, *, take_profit: str | None | object = _UNSET,
        stop_loss: str | None | object = _UNSET,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "category": "linear", "symbol": symbol, "positionIdx": 0,
            "tpslMode": "Full", "tpOrderType": "Market", "slOrderType": "Market",
        }
        if take_profit is not _UNSET:
            payload["takeProfit"] = take_profit or "0"
        if stop_loss is not _UNSET:
            payload["stopLoss"] = stop_loss or "0"
        if "takeProfit" not in payload and "stopLoss" not in payload:
            raise ValueError("At least one TP/SL field must be supplied")
        return self._post(
            "/v5/position/trading-stop", payload,
            accepted_ret_codes=frozenset({34040}),
        )

    def add_margin(self, symbol: str, margin: str) -> dict[str, Any]:
        return self._post("/v5/position/add-margin", {
            "category": "linear", "symbol": symbol, "positionIdx": 0, "margin": margin,
        })

    def _post(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        accepted_ret_codes: frozenset[int] = frozenset(),
        operation_name: str = "order request",
        full_body: bool = False,
    ) -> dict[str, Any]:
        from . import pass_memo
        pass_memo.written(self, path, BYBIT_SETTINGS_READS, BYBIT_SETTINGS_WRITES)
        compact = json.dumps(dict(payload), separators=(",", ":"), ensure_ascii=True)
        for attempt in range(2):
            self._request_budget.before("BYBIT", "POST", path)
            timestamp = str(self._clock_ms())
            signature_payload = f"{timestamp}{self._api_key}{self._recv_window_ms}{compact}"
            signature = hmac.new(
                self._api_secret.encode("utf-8"),
                signature_payload.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            headers = {
                "X-BAPI-API-KEY": self._api_key,
                "X-BAPI-TIMESTAMP": timestamp,
                "X-BAPI-SIGN": signature,
                "X-BAPI-RECV-WINDOW": str(self._recv_window_ms),
                "Content-Type": "application/json",
            }
            try:
                response = self._client.post(f"{self._base_url}{path}", content=compact, headers=headers)
                self._request_budget.observe("BYBIT", "POST", path, response)
                response.raise_for_status()
                body = response.json()
            except httpx.HTTPError as exc:
                raise BybitError(BYBIT_UNAVAILABLE_MESSAGE) from exc
            except ValueError as exc:
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE) from exc
            if isinstance(body, dict) and body.get("retCode") == 10002 and attempt == 0:
                self._sync_clock()
                continue
            if not isinstance(body, dict):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            ret_code = body.get("retCode")
            if ret_code != 0 and ret_code not in accepted_ret_codes:
                # Server failures do not prove non-execution. Duplicate IDs can
                # refer to the original accepted write; reconcile its identity.
                rejected = isinstance(ret_code, int) and ret_code not in {10000, 10016, 10014, 110072, 10006, 10018}
                raise BybitError(
                    (f"Bybit rejected the {operation_name}: " if rejected
                     else f"Bybit did not confirm the {operation_name}: ") +
                    f"{body.get('retMsg') or 'unknown exchange error'}",
                    rejected=rejected,
                    ret_code=ret_code if isinstance(ret_code, int) else None,
                )
            result = body.get("result")
            if not isinstance(result, dict):
                if ret_code in accepted_ret_codes:
                    return {}
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            return body if full_body else result
        raise BybitError(BYBIT_UNAVAILABLE_MESSAGE)

    def _sync_clock(self) -> None:
        try:
            started_ms = int(time.time() * 1000)
            self._request_budget.before("BYBIT", "GET", "/v5/market/time")
            response = self._client.get(f"{self._base_url}/v5/market/time")
            self._request_budget.observe("BYBIT", "GET", "/v5/market/time", response)
            response.raise_for_status()
            finished_ms = int(time.time() * 1000)
            body = response.json()
            result = body.get("result") or {}
            server_ms = int(result.get("timeNano") or 0) // 1_000_000
            if not server_ms:
                server_ms = int(result.get("timeSecond") or 0) * 1000
            if server_ms:
                # Use the request midpoint so network latency does not become
                # part of the estimated local/server clock difference.
                offset_ms = server_ms - ((started_ms + finished_ms) // 2)
                self._clock_ms = lambda: int(time.time() * 1000) + offset_ms
        except (httpx.HTTPError, ValueError, TypeError):
            return

    def _get(self, path: str, params: Mapping[str, str | int]) -> dict[str, Any]:
        # the same memo of reads inside one coin's pass as Binance (pass_memo.py).
        from . import pass_memo
        return pass_memo.read(self, 'BYBIT', path, params, True,
                              lambda: self._get_exchange(path, params), BYBIT_SETTINGS_READS)

    def _get_exchange(self, path: str, params: Mapping[str, str | int]) -> dict[str, Any]:
        query = urlencode(list(params.items()))
        last_error: Exception | None = None
        for attempt in range(2):
            self._request_budget.before("BYBIT", "GET", path, params)
            timestamp = str(self._clock_ms())
            payload = f"{timestamp}{self._api_key}{self._recv_window_ms}{query}"
            signature = hmac.new(
                self._api_secret.encode("utf-8"),
                payload.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            headers = {
                "X-BAPI-API-KEY": self._api_key,
                "X-BAPI-TIMESTAMP": timestamp,
                "X-BAPI-SIGN": signature,
                "X-BAPI-RECV-WINDOW": str(self._recv_window_ms),
            }
            try:
                url = f"{self._base_url}{path}"
                if query:
                    url = f"{url}?{query}"
                response = self._client.get(url, headers=headers)
                self._request_budget.observe("BYBIT", "GET", path, response)
                response.raise_for_status()
                body = response.json()
            except httpx.HTTPError as exc:
                last_error = exc
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {429,403}:
                    raise _read_failure(BYBIT_UNAVAILABLE_MESSAGE, exc.response) from exc
                if attempt == 0:
                    continue
                raise BybitError(BYBIT_UNAVAILABLE_MESSAGE) from exc
            except ValueError as exc:
                last_error = exc
                if attempt == 0:
                    continue
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE) from exc
            if isinstance(body, dict) and body.get("retCode") == 10002 and attempt == 0:
                self._sync_clock()
                continue
            if not isinstance(body, dict):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            if body.get("retCode") != 0:
                message = str(body.get("retMsg") or "unknown exchange error")
                code = body.get("retCode")
                if code in (33004, 10003):
                    from .interface import connection_rejected
                    status = 'key_expired' if code == 33004 else 'reconnect_required'
                    reason = ('The Bybit key has expired (33004).'
                              if code == 33004 else 'Bybit rejected the key or its trading mode (10003).')
                    raise _read_failure(connection_rejected(self, status, reason), response, body)
                raise _read_failure(f"Bybit rejected the request: {message}", response, body)
            result = body.get("result")
            if not isinstance(result, dict):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            return result
        message = (
            BYBIT_INVALID_RESPONSE_MESSAGE
            if isinstance(last_error, ValueError)
            else BYBIT_UNAVAILABLE_MESSAGE
        )
        raise BybitError(message) from last_error

    def _public_get(self, path: str, params: Mapping[str, str | int]) -> dict[str, Any]:
        from . import pass_memo
        return pass_memo.read(self, 'BYBIT', path, params, False,
                              lambda: self._public_get_exchange(path, params), BYBIT_SETTINGS_READS)

    def _public_get_exchange(self, path: str, params: Mapping[str, str | int]) -> dict[str, Any]:
        query = urlencode(list(params.items()))
        try:
            self._request_budget.before("BYBIT", "GET", path, params)
            response = self._client.get(f"{self._base_url}{path}?{query}")
            self._request_budget.observe("BYBIT", "GET", path, response)
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPError as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                raise _read_failure(BYBIT_UNAVAILABLE_MESSAGE, exc.response) from exc
            raise BybitError(BYBIT_UNAVAILABLE_MESSAGE) from exc
        except ValueError as exc:
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE) from exc
        if not isinstance(body, dict) or body.get("retCode") != 0:
            if not isinstance(body, dict):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            message = str(body.get("retMsg") or "unknown exchange error")
            raise _read_failure(f"Bybit rejected the market request: {message}", response, body)
        result = body.get("result")
        if not isinstance(result, dict):
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
        return result


class BybitMarketClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None
        self._request_budget = budget_for(self._owns_client)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> BybitMarketClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def klines(
        self, symbol: str, interval: str, limit: int,
        *, start_ms: int | None = None, end_ms: int | None = None,
    ) -> dict[str, Any]:
        params = {"category": "linear", "symbol": symbol, "interval": interval, "limit": limit}
        if start_ms is not None:
            params["start"] = start_ms
        if end_ms is not None:
            params["end"] = end_ms
        return self._get(
            "/v5/market/kline",
            params,
        )

    def instrument_info(self, symbol: str) -> dict[str, Any]:
        return self._get(
            "/v5/market/instruments-info",
            {"category": "linear", "symbol": symbol},
        )

    def historical_contracts(self, symbols: tuple[str, ...]) -> list[dict[str, Any]]:
        contracts = []
        for symbol in symbols:
            result = self.instrument_info(symbol)
            rows = result.get("list")
            if result.get("category") != "linear" or not isinstance(rows, list):
                raise BybitError("Bybit did not confirm linear contract metadata.")
            for row in rows:
                if not isinstance(row, dict) or row.get("symbol") != symbol:
                    raise BybitError("Bybit contract symbol mismatch.")
                contracts.append({
                    "symbol": symbol, "listing_ms": row.get("launchTime"),
                    "delivery_ms": row.get("deliveryTime"), "trading": row.get("status") == "Trading",
                    "usdt_perpetual": (row.get("contractType") == "LinearPerpetual"
                                       and row.get("quoteCoin") == row.get("settleCoin") == "USDT"
                                       and row.get("isPreListing") is not True),
                })
        return contracts

    def historical_trade_candles(self, symbol: str, limit: int, *,
                                 start_ms: int, end_ms: int) -> dict[str, Any]:
        result = self.klines(symbol, "60", limit, start_ms=start_ms, end_ms=end_ms)
        if result.get("category") != "linear" or result.get("symbol") != symbol:
            raise BybitError("Bybit candle market or symbol mismatch.")
        return result

    def historical_funding_rates(self, symbol: str, start_ms: int, end_ms: int,
                                 limit: int) -> list[tuple[Any, Any]]:
        result = self._get("/v5/market/funding/history", {
            "category": "linear", "symbol": symbol, "startTime": start_ms, "endTime": end_ms, "limit": limit,
        })
        rows = result.get("list")
        if (result.get("category") != "linear" or not isinstance(rows, list)
                or any(not isinstance(row, dict) or row.get("symbol") != symbol for row in rows)):
            raise BybitError("Bybit funding history market or symbol mismatch.")
        return [(row.get("fundingRateTimestamp"), row.get("fundingRate")) for row in rows]

    def ticker(self, symbol: str | None = None) -> dict[str, Any]:
        params: dict[str, str] = {"category": "linear"}
        if symbol:
            params["symbol"] = symbol
        return self._get("/v5/market/tickers", params)

    def orderbook(self, symbol: str, limit: int = 50) -> dict[str, Any]:
        return self._get(
            "/v5/market/orderbook",
            {"category": "linear", "symbol": symbol, "limit": limit},
        )

    def open_interest(self, symbol: str, interval: str = "5min", limit: int = 2) -> dict[str, Any]:
        return self._get(
            "/v5/market/open-interest",
            {
                "category": "linear", "symbol": symbol,
                "intervalTime": interval, "limit": limit,
            },
        )

    def _get(self, path: str, params: Mapping[str, str | int]) -> dict[str, Any]:
        query = urlencode(list(params.items()))
        try:
            self._request_budget.before("BYBIT", "GET", path, params)
            response = self._client.get(f"{self._base_url}{path}?{query}")
            self._request_budget.observe("BYBIT", "GET", path, response)
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPError as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                raise _read_failure(BYBIT_UNAVAILABLE_MESSAGE, exc.response) from exc
            raise BybitError(BYBIT_UNAVAILABLE_MESSAGE) from exc
        except ValueError as exc:
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE) from exc
        if not isinstance(body, dict) or body.get("retCode") != 0:
            if not isinstance(body, dict):
                raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
            message = str(body.get("retMsg") or "unknown exchange error")
            raise _read_failure(f"Bybit rejected the market request: {message}", response, body)
        result = body.get("result")
        if not isinstance(result, dict):
            raise BybitError(BYBIT_INVALID_RESPONSE_MESSAGE)
        return result
