from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .exchange.interface import ExchangeAdapter, adapter_type, watch_connection
from .exchange.wallet_cash import usdt_availability
from .binance_facts import BinanceFactsRepository
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient
from .config import ConfigurationError, ExchangeRuntimeConfig
from .exchange.bybit import BybitClient, BybitError, account_margin_mode
from .repositories import CalculatorOrderRepository, GridRepository, ProfileRepository
from .security import SecurityService


class ExchangeConnectionError(RuntimeError):
    """The user's exchange connection is absent or unsupported."""


def _nonzero(value: Any) -> bool:
    try:
        return Decimal(str(value or "0")) != 0
    except InvalidOperation:
        return False


def _decimal_or_zero(value: Any) -> Decimal:
    try:
        parsed = Decimal(str(value or "0"))
        return parsed if parsed.is_finite() else Decimal("0")
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _list(result: dict[str, Any]) -> list[dict[str, Any]]:
    rows = result.get("list") or []
    return [row for row in rows if isinstance(row, dict)]


def _as_of() -> str:
    return datetime.now(timezone.utc).isoformat()


def _build_account(wallet: dict[str, Any], *, exchange: str = '', margin_mode: str = '') -> dict[str, Any]:
    accounts = _list(wallet)
    account = accounts[0] if accounts else {}
    coins = [coin for coin in account.get("coin", []) if isinstance(coin, dict)]
    usdt = next((coin for coin in coins if coin.get("coin") == "USDT"), None)
    if usdt is None:
        raise BybitError("Bybit response does not contain the USDT wallet")
    availability = usdt_availability(wallet, exchange or wallet.get('exchange','BYBIT'), margin_mode)
    in_work = None
    try:
        balance = Decimal(str(usdt.get('walletBalance')))
        available = Decimal(str(availability['availableUsdt']))
        if balance.is_finite() and available.is_finite() and balance >= available >= 0:
            in_work = str(balance - available)
    except (InvalidOperation, TypeError, ValueError):
        pass
    return {
        "asset": "USDT",
        "equity": str(usdt.get("equity") or "0"),
        "walletBalance": str(usdt.get("walletBalance") or "0"),
        "unrealisedPnl": str(usdt.get("unrealisedPnl") or "0"),
        **availability,
        "inWorkUsdt": in_work,
    }


def _build_positions(
    positions: dict[str, Any], *, account_margin_mode_value: str = "",
) -> list[dict[str, Any]]:
    active_positions = [row for row in _list(positions) if _nonzero(row.get("size"))]

    def margin_mode(row: dict[str, Any]) -> str:
        explicit = str(row.get("marginMode") or "")
        if explicit:
            return explicit
        # Bybit UTA always returns deprecated tradeMode=0. The fresh account
        # mode is authoritative for every position in that account.
        return account_margin_mode_value

    def allocated_margin(row: dict[str, Any]) -> tuple[str, str]:
        if margin_mode(row) != "ISOLATED_MARGIN":
            return "", ""
        if row.get("isolatedWallet") not in (None, ""):
            return str(row.get("isolatedWallet")), "BINANCE_ISOLATED_WALLET"
        if row.get("positionIM") not in (None, ""):
            return str(row.get("positionIM")), "BYBIT_POSITION_IM"
        return "", ""

    return [
        {
            "symbol": row.get("symbol", ""),
            "side": row.get("side", ""),
            "size": str(row.get("size") or "0"),
            "avgPrice": str(row.get("avgPrice") or ""),
            "markPrice": str(row.get("markPrice") or ""),
            "stopLoss": str(row.get("stopLoss") or ""),
            "takeProfit": str(row.get("takeProfit") or ""),
            "takeProfitExecution": (
                "MARKET_TAKER" if _nonzero(row.get("takeProfit")) else ""
            ),
            "unrealisedPnl": str(row.get("unrealisedPnl") or "0"),
            "leverage": str(row.get("leverage") or ""),
            "liquidationPrice": str(row.get("liqPrice") or ""),
            "marginMode": margin_mode(row),
            "allocatedMargin": allocated_margin(row)[0],
            "allocatedMarginSource": allocated_margin(row)[1],
            "initialMargin": str(
                row.get("positionInitialMargin")
                or row.get("initialMargin")
                or ""
            ),
            "openOrderInitialMargin": (
                str(row["openOrderInitialMargin"])
                if row.get("openOrderInitialMargin") not in (None, "") else None
            ),
            "marginAsset": str(row.get("marginAsset") or "USDT"),
        }
        for row in active_positions
    ]


def _build_open_orders(
    orders: dict[str, Any], tickers: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    ticker_by_symbol = {
        str(row.get("symbol") or ""): row
        for row in _list(tickers or {})
        if row.get("symbol")
    }
    return [
        {
            "orderId": row.get("orderId", ""),
            "symbol": row.get("symbol", ""),
            "side": row.get("side", ""),
            "orderType": row.get("orderType", ""),
            "price": str(row.get("price") or ""),
            "triggerPrice": str(row.get("triggerPrice") or ""),
            "stopOrderType": str(row.get("stopOrderType") or ""),
            "closePosition": row.get("closePosition") is True,
            "currentPrice": str(
                (
                    ticker_by_symbol.get(str(row.get("symbol") or ""), {}).get(
                        "ask1Price" if row.get("side") == "Buy" else "bid1Price"
                    )
                    or ticker_by_symbol.get(str(row.get("symbol") or ""), {}).get("lastPrice")
                    or ""
                )
            ),
            "quantity": str(row.get("qty") or "0"),
            "leavesQty": str(row['leavesQty']) if row.get('leavesQty') not in (None,'') else None,
            "cumExecQty": str(row['cumExecQty']) if row.get('cumExecQty') not in (None,'') else None,
            "reduceOnly": row.get("reduceOnly") is True,
            "status": row.get("orderStatus", ""),
            "createdAt": str(row.get("createdTime") or ""),
        }
        for row in _list(orders)
    ]


def _closed_pnl_summary(rows: list[dict[str, Any]]) -> tuple[str | None, str | None, dict[str, str]]:
    net_values = [row.get("closedPnl") for row in rows]
    net_total = None if any(value in (None, "") for value in net_values) else format(
        sum((_decimal_or_zero(value) for value in net_values), Decimal("0")), "f",
    )
    gross_values = [row.get("grossPnlUsdt") for row in rows]
    gross_total = None if any(value in (None, "") for value in gross_values) else format(
        sum((_decimal_or_zero(value) for value in gross_values), Decimal("0")), "f",
    )
    fees: dict[str, Decimal] = {}
    for row in rows:
        for asset, amount in (row.get("feeByAsset") or {}).items():
            fees[str(asset)] = fees.get(str(asset), Decimal("0")) + _decimal_or_zero(amount)
    return net_total, gross_total, {
        asset: format(amount, "f") for asset, amount in sorted(fees.items())
    }


def _market_net(row: dict[str, Any], bnb_usdt: Decimal | None) -> tuple[str | None, str | None]:
    if row.get("closedPnl") not in (None, ""):
        return str(row["closedPnl"]), None
    gross = row.get("grossPnlUsdt")
    fees = row.get("feeByAsset") or {}
    if gross in (None, "") or not fees:
        return None, None
    total = Decimal("0")
    for asset, amount in fees.items():
        if asset == "USDT":
            total += _decimal_or_zero(amount)
        elif asset == "BNB" and bnb_usdt is not None:
            total += _decimal_or_zero(amount) * bnb_usdt
        else:
            return None, None
    return format(_decimal_or_zero(gross) - total, "f"), format(total, "f")


def _market_net_total(rows: list[dict[str, Any]], bnb_usdt: Decimal | None) -> str | None:
    values = [_market_net(row, bnb_usdt)[0] for row in rows]
    if any(value is None for value in values):
        return None
    return format(sum((Decimal(value) for value in values if value is not None), Decimal("0")), "f")


def _build_closed_trades(closed_pnl: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    closed_trades = sorted(
        _list(closed_pnl),
        key=lambda row: _decimal_or_zero(
            row.get("updatedTime") or row.get("createdTime")
        ),
        reverse=True,
    )
    closed_pnl_total, _, _ = _closed_pnl_summary(closed_trades)
    mapped = []
    for row in closed_trades:
        closed_value = row.get("closedPnl")
        open_fee = row.get("openFee")
        close_fee = row.get("closeFee")
        exact_bybit_fees = (
            closed_value not in (None, "")
            and open_fee not in (None, "")
            and close_fee not in (None, "")
        )
        fees = {
            str(asset): str(amount)
            for asset, amount in (row.get("feeByAsset") or {}).items()
        }
        gross = row.get("grossPnlUsdt")
        if exact_bybit_fees:
            bybit_fee_total = _decimal_or_zero(open_fee) + _decimal_or_zero(close_fee)
            if not fees:
                fees = {"USDT": format(bybit_fee_total, "f")}
            if gross in (None, ""):
                gross = _decimal_or_zero(closed_value) + bybit_fee_total
        mapped.append({
            "orderId": row.get("orderId", ""),
            "symbol": row.get("symbol", ""),
            "side": row.get("side", ""),
            "quantity": str(row.get("qty") or "0"),
            "closedQuantity": str(row.get("closedSize") or ""),
            "entryPrice": str(row.get("avgEntryPrice") or ""),
            "exitPrice": str(row.get("avgExitPrice") or ""),
            "closedPnl": None if closed_value in (None, "") else str(closed_value),
            "grossPnlUsdt": None if gross in (None, "") else str(gross),
            "pnlStatus": str(row.get("pnlStatus") or ("NET_CONFIRMED" if closed_value not in (None, "") else "NET_UNCONFIRMED")),
            "feeByAsset": fees,
            "openFee": None if open_fee in (None, "") else str(open_fee),
            "closeFee": None if close_fee in (None, "") else str(close_fee),
            "closedAt": str(row.get("updatedTime") or row.get("createdTime") or ""),
        })
    return mapped, closed_pnl_total


def build_dashboard(
    wallet: dict[str, Any],
    positions: dict[str, Any],
    orders: dict[str, Any],
    closed_pnl: dict[str, Any],
    tickers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    closed_trades, closed_pnl_total = _build_closed_trades(closed_pnl)
    return {
        "asOf": _as_of(),
        "account": _build_account(wallet),
        "positions": _build_positions(positions),
        "openOrders": _build_open_orders(orders, tickers),
        "closedTradesPnlUsdt": closed_pnl_total,
        "closedTrades": closed_trades,
    }


def annotate_open_order_management(
    dashboard: dict[str, Any],
    grid_rows: list[dict[str, Any]],
    calculator_rows: list[dict[str, Any]],
    grid_closed_order_ids: set[str] | None = None,
    calculator_closed_order_ids: set[str] | None = None,
    neutral_closed_order_keys: dict[tuple[str, str], str] | set[tuple[str, str]] | None = None,
    partial_closes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    grid_symbols: dict[str, dict[str, Any]] = {}
    grid_orders_by_id: dict[tuple[str, str], dict[str, Any]] = {}
    neutral_symbols: set[str] = set()
    for row in grid_rows:
        symbol = str(row.get("symbol") or "")
        if symbol:
            grid_symbols[symbol] = row
            if row.get("ownership_scope") == "NEUTRAL":
                neutral_symbols.add(symbol)
        order_id = str(row.get("exchange_order_id") or "")
        if order_id:
            grid_orders_by_id[(symbol, order_id)] = row

    calculator_symbols: set[str] = set()
    calculator_entry_ids: set[str] = set()
    calculator_take_profit_ids: set[str] = set()
    grid_maker_take_profit: dict[str, str] = {}
    for row in calculator_rows:
        symbol = str(row.get("symbol") or "")
        if symbol:
            calculator_symbols.add(symbol)
        entry_id = str(row.get("exchange_order_id") or "")
        take_profit_id = str(row.get("take_profit_exchange_order_id") or "")
        if entry_id:
            calculator_entry_ids.add(entry_id)
        if take_profit_id:
            calculator_take_profit_ids.add(take_profit_id)

    for order in dashboard.get("openOrders", []):
        order_id = str(order.get("orderId") or "")
        symbol = str(order.get("symbol") or "")
        owner = grid_orders_by_id.get((symbol, order_id))
        if owner is not None:
            order["strategyOrderRole"] = str(owner.get("role") or "")
            order["management"] = (
                "NEUTRAL_GRID" if owner.get("ownership_scope") == "NEUTRAL" else "GRID_ORDER" if owner.get("ownership_scope") != "EXACT_ID"
                else "GRID_PROTECTION"
            )
            order["initiator"] = (owner.get("grid_type") or "NEUTRAL") if order["management"] == "NEUTRAL_GRID" else "GRID"
            if (
                owner.get("role") == "FINAL_CLOSE"
                and str(owner.get("order_type") or "").lower() == "limit"
                and owner.get("post_only") is True
            ):
                grid_maker_take_profit[symbol] = str(order.get("price") or "")
        elif symbol in neutral_symbols:
            order["management"] = "NEUTRAL_GRID"
            order["initiator"] = "UNKNOWN"
            order["strategyOrderRole"] = ""
        elif symbol in grid_symbols:
            order["management"] = "GRID_PROTECTION"
            order["initiator"] = "GRID"
            order["strategyOrderRole"] = "GRID_PROTECTION"
        elif order_id in calculator_entry_ids:
            order["management"] = "CALCULATOR_ENTRY"
            order["initiator"] = "CALCULATOR"
            order["strategyOrderRole"] = "CALCULATOR_ENTRY"
        elif order_id in calculator_take_profit_ids or symbol in calculator_symbols:
            order["management"] = "CALCULATOR_PROTECTION"
            order["initiator"] = "CALCULATOR"
            order["strategyOrderRole"] = (
                "CALCULATOR_TP" if order_id in calculator_take_profit_ids
                else "CALCULATOR_PROTECTION"
            )
        else:
            order["management"] = "MANUAL"
            order["initiator"] = "EXTERNAL"
            order["strategyOrderRole"] = ""

    for position in dashboard.get("positions", []):
        symbol = str(position.get("symbol") or "")
        if symbol in grid_symbols:
            position["initiator"] = (grid_symbols[symbol].get("grid_type") or "NEUTRAL") if symbol in neutral_symbols else "GRID"
            if _nonzero(grid_maker_take_profit.get(symbol)):
                position["takeProfit"] = grid_maker_take_profit[symbol]
                position["takeProfitExecution"] = "LIMIT_MAKER"
        elif symbol in calculator_symbols:
            position["initiator"] = "CALCULATOR"
        else:
            position["initiator"] = "UNKNOWN"

    grid_closed = grid_closed_order_ids or set()
    calculator_closed = calculator_closed_order_ids or set()
    for trade in dashboard.get("closedTrades", []):
        order_id = str(trade.get("orderId") or "")
        key = (str(trade.get("symbol") or ""), order_id)
        if key in (neutral_closed_order_keys or {}):
            trade["initiator"] = neutral_closed_order_keys[key] if isinstance(neutral_closed_order_keys, dict) else "NEUTRAL"
        elif order_id in grid_closed:
            trade["initiator"] = "GRID"
        elif order_id in calculator_closed:
            trade["initiator"] = "CALCULATOR"
        else:
            trade["initiator"] = "UNKNOWN"
    partial_by_key={(r['symbol'],str(r['exchange_order_id'])):r for r in (partial_closes or [])}
    for name in ('openOrders','closedTrades'):
        for item in dashboard.get(name,[]):
            partial=partial_by_key.get((item.get('symbol'),str(item.get('orderId'))))
            if not partial:continue
            item['initiator']=(partial.get('grid_type') or 'NEUTRAL') if partial['owner_kind']=='SIGNED' else 'GRID' if partial['owner_kind']=='GRID' else 'CALCULATOR' if partial['owner_kind']=='CALCULATOR' else 'EXTERNAL'
            if name=='openOrders':
                item.update(management='PARTIAL_CLOSE',strategyOrderRole='PARTIAL_CLOSE',partialCloseId=str(partial['id']))
    return dashboard


class DashboardService:
    def __init__(
        self,
        profiles: ProfileRepository,
        security: SecurityService,
        config: ExchangeRuntimeConfig,
        grids: GridRepository | None = None,
        calculator_orders: CalculatorOrderRepository | None = None,
    ) -> None:
        self._profiles = profiles
        self._security = security
        self._config = config
        self._grids = grids
        self._calculator_orders = calculator_orders

    def _connection(self, user_id: str, connection_id: str | None = None) -> tuple[dict[str, Any], str, str]:
        row = self._profiles.exchange_connection(user_id, connection_id)
        if not row:
            raise ExchangeConnectionError("Configure an exchange connection first")
        if row["exchange"] not in {"BYBIT", "BINANCE"}:
            raise ExchangeConnectionError("This exchange adapter is not implemented yet")
        key = self._security.decrypt(row["api_key_ciphertext"])
        secret = self._security.decrypt(row["api_secret_ciphertext"])
        if not key or not secret:
            raise ExchangeConnectionError("Exchange API key and secret are missing")
        return row, key, secret

    def _client(self, row: dict[str, Any], key: str, secret: str) -> ExchangeAdapter:
        try:
            base_url = self._config.base_url_for(row["exchange"], row["trading_mode"])
        except ConfigurationError as exc:
            raise ExchangeConnectionError(str(exc)) from exc
        extra = {}
        if row['exchange']=='BINANCE' and hasattr(self._profiles,'database'):
            extra['execution_sink'] = BinanceFactsRepository(self._profiles.database).sink(str(row['id']))
        client = adapter_type(row["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
            base_url=base_url,
            api_key=key,
            api_secret=secret,
            timeout_seconds=self._config.request_timeout_seconds,
            recv_window_ms=self._config.recv_window_ms,
            **extra,
        )
        return watch_connection(client, getattr(self._profiles, 'database', None), row)

    @staticmethod
    def _exchange_account(row: dict[str, Any]) -> dict[str, str]:
        return {
            "id": str(row["id"]), "title": row["title"],
            "exchange": row["exchange"], "tradingMode": row["trading_mode"],
        }

    def _annotate(
        self,
        user_id: str,
        row: dict[str, Any],
        dashboard: dict[str, Any],
        *,
        include_closed_order_ids: bool = False,
    ) -> dict[str, Any]:
        if self._grids is None or self._calculator_orders is None:
            return dashboard
        open_order_ids = {
            str(order.get("orderId") or "")
            for order in dashboard.get("openOrders", [])
            if order.get("orderId")
        }
        grid_rows = self._grids.managed_orders_for_exchange_connection(
            user_id, str(row["id"]),
        )
        grid_rows.extend(self._grids.managed_orders_by_exchange_order_ids(open_order_ids, user_id=user_id, exchange_connection_id=str(row["id"])))
        calculator_rows = self._calculator_orders.managed_orders_for_exchange_connection(
            user_id, str(row["id"]),
        )
        calculator_rows.extend(
            self._calculator_orders.managed_orders_by_exchange_order_ids(open_order_ids, user_id=user_id, exchange_connection_id=str(row["id"]))
        )
        grid_closed_order_ids = (
            self._grids.closed_order_ids_for_exchange_connection(user_id, str(row["id"]))
            if include_closed_order_ids else None
        )
        calculator_closed_order_ids = (
            self._calculator_orders.closed_order_ids_for_exchange_connection(
                user_id, str(row["id"]),
            ) if include_closed_order_ids else None
        )
        neutral_closed = self._grids.neutral_closed_order_keys(
            user_id, str(row['id']),
            {str(trade['orderId']) for trade in dashboard.get('closedTrades', []) if trade.get('orderId')},
        ) if include_closed_order_ids else None
        return annotate_open_order_management(
            dashboard,
            grid_rows,
            calculator_rows,
            grid_closed_order_ids,
            calculator_closed_order_ids,
            neutral_closed,
            self._grids.partial_closes_for_account(user_id,str(row['id']),open_order_ids | {
                str(t['orderId']) for t in dashboard.get('closedTrades',[]) if t.get('orderId')
            }) if callable(getattr(self._grids,'partial_closes_for_account',None)) else None,
        )

    def _demo_section(self, user_id: str, connection_id: str, section: str) -> dict[str, Any] | None:
        """Read-only demo: placeholder account data instead of a private exchange read."""
        from .demo import account_snapshot
        exchange_connection = getattr(self._profiles, 'exchange_connection', None)
        row = exchange_connection(user_id, connection_id) if callable(exchange_connection) else None
        fixture = account_snapshot(row['exchange'], section) if row else None
        if fixture is None:
            return None
        result = {**fixture, "exchangeAccount": self._exchange_account(row)}
        if section != "summary":
            self._annotate(user_id, row, result, include_closed_order_ids=False)
        if section == "positions":
            result.pop("openOrders", None)
        return result

    def load_section(
        self, user_id: str, connection_id: str, section: str, *, day_start_ms: int | None = None,
        history_from_ms: int | None = None, history_to_ms: int | None = None,
        history_symbols: list[str] | None = None,
        history_order_ids: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        database=getattr(self._profiles,'database',None)
        if section=='closed-trades' and database is not None:
            row=self._profiles.exchange_connection(user_id,connection_id)
            if not row:raise ExchangeConnectionError('History account not found.')
            from .closed_trade_archive import read
            result=read(database,row,day_start_ms=day_start_ms,history_from_ms=history_from_ms,
                history_to_ms=history_to_ms,history_symbols=history_symbols,history_order_ids=history_order_ids)
            result['exchangeAccount']=self._exchange_account(row)
            self._annotate(user_id,row,result,include_closed_order_ids=True)
            return result
        demo = self._demo_section(user_id, connection_id, section)
        if demo is not None:
            return demo
        row, key, secret = self._connection(user_id, connection_id)
        result: dict[str, Any] = {
            "asOf": _as_of(),
            "exchangeAccount": self._exchange_account(row),
        }
        with self._client(row, key, secret) as client:
            if row['exchange'] == 'BINANCE' and client is not None:
                client._dashboard_poll = True
            if section == "summary":
                wallet=client.wallet_balance()
                margin_mode=''
                if row['exchange']=='BYBIT':
                    try:
                        margin_mode=account_margin_mode(client.account_info())
                    except (BybitError,ValueError):
                        pass
                result["account"] = _build_account(wallet,exchange=row['exchange'],margin_mode=margin_mode)
                if row['exchange'] == 'BINANCE':
                    try:
                        bnb = client.bnb_balance()
                        result['account'].update(bnbBalance=bnb['balance'], bnbAvailableBalance=bnb['availableBalance'])
                    except BybitError:
                        result['account'].update(bnbBalance=None, bnbAvailableBalance=None)
            elif section == "positions":
                current_margin_mode = ""
                if row['exchange'] == 'BYBIT':
                    try:
                        current_margin_mode = account_margin_mode(client.account_info())
                    except BybitError:
                        # Position facts remain usable; margin stays explicitly
                        # unavailable when its account mode cannot be confirmed.
                        current_margin_mode = ""
                result["positions"] = _build_positions(
                    client.positions(), account_margin_mode_value=current_margin_mode,
                )
                # A Grid maker TP is an open Limit order rather than a Bybit
                # position field. Keep the exchange snapshot authoritative for
                # the visible TP, then discard the helper rows from this section.
                symbols={position['symbol'] for position in result['positions']}
                scoped=getattr(client,'open_orders_for_symbols',None)
                result["openOrders"] = _build_open_orders(scoped(symbols) if callable(scoped) else client.open_orders())
            elif section == "open-orders":
                native_orders=client.open_orders()
                symbols={order['symbol'] for order in native_orders.get('list',[])}
                try:
                    scoped=getattr(client,'tickers_for_symbols',None)
                    tickers = scoped(symbols) if callable(scoped) else client.tickers()
                except BybitError:
                    tickers = {"list": []}
                result["openOrders"] = _build_open_orders(native_orders, tickers)
            elif section == "closed-trades":
                if row['exchange'] == 'BINANCE':
                    from .binance_history import snapshot
                    bnb_mark = None
                    try:
                        bnb_mark = client.mark_price('BNBUSDT')
                    except BybitError:
                        pass
                    bnb_usdt = Decimal(bnb_mark['price']) if bnb_mark else None
                    result['bnbUsdtMarkPrice'] = bnb_mark['price'] if bnb_mark else None
                    result['bnbUsdtMarkTime'] = bnb_mark['time'] if bnb_mark else None
                    result['marketNetBasis'] = 'CURRENT_BINANCE_FUTURES_MARK_PRICE' if bnb_mark else 'UNAVAILABLE'
                    identity = (str(row['id']), self._config.base_url_for('BINANCE', row['trading_mode']), hashlib.sha256(key.encode()).hexdigest(), str(row.get('verified_at')))
                    if day_start_ms is not None:
                        today = snapshot((*identity, 'today', day_start_ms), lambda: self._client(row, key, secret), since_ms=day_start_ms)
                        today_net, today_gross, today_fees = _closed_pnl_summary(today['list'])
                        result['todayPnlUsdt'] = today_net if today['historyStatus'] != 'LOADING' else None
                        result['todayGrossPnlUsdt'] = today_gross if today['historyStatus'] != 'LOADING' else None
                        result['todayFeeByAsset'] = today_fees if today['historyStatus'] != 'LOADING' else {}
                        result['todayNetPnlMarketUsdt'] = (_market_net_total(today['list'], bnb_usdt)
                                                           if today['historyStatus'] != 'LOADING' else None)
                        result['todayPnlStatus'] = today['historyStatus']
                        result['dailyCashFlows'] = today.get('dailyCashFlows')
                    if history_symbols is not None:
                        selected = [snapshot((*identity, 'grid-symbol', symbol),
                            lambda: self._client(row, key, secret),
                            history_method='closed_pnl_for_symbol', history_options={'symbol': symbol},
                            with_callbacks=False,
                            **({'required_order_ids':history_order_ids.get(symbol,[])} if history_order_ids is not None else {}))
                            for symbol in sorted(set(history_symbols))]
                        history = {'list': [trade for part in selected for trade in part['list']],
                                   'historyStatus': 'LOADING' if any(part['historyStatus']=='LOADING' for part in selected)
                                   else 'REFRESHING' if any(part['historyStatus']=='REFRESHING' for part in selected) else 'READY',
                                   'historyScope': 'BINANCE_WORKING_GRID_SYMBOLS',
                                   'historyWarning': next((part.get('historyWarning') for part in selected if part.get('historyWarning')), None)}
                    else:
                        history = (today if history_from_ms == day_start_ms and history_to_ms is None and day_start_ms is not None else
                               snapshot((*identity, 'range', history_from_ms, history_to_ms),
                                        lambda: self._client(row, key, secret), since_ms=history_from_ms)
                               if history_from_ms is not None else
                               snapshot(identity, lambda: self._client(row, key, secret)))
                    if day_start_ms is not None and today['historyStatus'] != 'LOADING' and history['historyStatus'] == 'LOADING':
                        confirmed = {str(item['orderId']): item for item in history['list']}
                        confirmed.update({str(item['orderId']): item for item in today['list']})
                        history = {**history, 'list': list(confirmed.values())}
                else:
                    from .binance_history import snapshot
                    identity = ('BYBIT', str(row['id']), self._config.base_url_for('BYBIT', row['trading_mode']),
                                hashlib.sha256(key.encode()).hexdigest(), str(row.get('verified_at')))
                    def reconcile(rows):
                        if self._grids is not None:
                            self._grids.reconcile_closed_pnl_facts(user_id, str(row['id']), rows)
                    if history_from_ms is not None:
                        history = snapshot((*identity, 'range', history_from_ms, history_to_ms),
                            lambda: self._client(row, key, secret), since_ms=history_from_ms,
                            until_ms=history_to_ms-1 if history_to_ms is not None else None,
                            history_method='closed_pnl_range', exchange_name='Bybit',
                            history_scope='BYBIT_SELECTED_CLOSED_PNL_RANGE', on_complete=reconcile)
                    else:
                        history = snapshot(identity, lambda: self._client(row, key, secret),
                                           history_method='closed_pnl_history', exchange_name='Bybit',
                                           history_scope='BYBIT_AVAILABLE_CLOSED_PNL_HISTORY', on_complete=reconcile,
                                           **({'required_order_ids':[v for ids in history_order_ids.values() for v in ids]}
                                              if history_order_ids is not None else {}))
                    if day_start_ms is not None:
                        if callable(getattr(client, 'daily_cash_flows', None)):
                            cash = snapshot((*identity, 'daily-cash', day_start_ms),
                                lambda: self._client(row, key, secret), since_ms=day_start_ms,
                                history_method='daily_cash_flows', with_callbacks=False, exchange_name='Bybit')
                            result['dailyCashFlows'] = cash.get('dailyCashFlows')
                        try:
                            if history_from_ms is not None:
                                today = history if history_from_ms == day_start_ms and history_to_ms is None else snapshot(
                                    (*identity, 'range', day_start_ms, None), lambda: self._client(row, key, secret),
                                    since_ms=day_start_ms, history_method='closed_pnl_range', exchange_name='Bybit',
                                    history_scope='BYBIT_SELECTED_CLOSED_PNL_RANGE')
                                result['todayPnlUsdt'] = _closed_pnl_summary(today['list'])[0] if today['historyStatus'] != 'LOADING' else None
                                result['todayPnlStatus'] = today['historyStatus']
                            else:
                                recent = client.closed_pnl().get('list') or []
                                today_rows = [trade for trade in recent if int(trade.get('updatedTime') or 0) >= day_start_ms]
                                result['todayPnlUsdt'] = _closed_pnl_summary(today_rows)[0]
                        except BybitError:
                            result['todayPnlUsdt'] = None
                            result['todayPnlStatus'] = 'UNAVAILABLE'
                if history_from_ms is not None:
                    history = {**history, 'list': [trade for trade in history['list']
                        if int(trade.get('updatedTime') or 0) >= history_from_ms
                        and (history_to_ms is None or int(trade.get('updatedTime') or 0) < history_to_ms)]}
                    result['historySelection'] = 'RANGE'
                else:
                    result['historySelection'] = 'ALL'
                result.update({name: history.get(name) for name in ('historyStatus', 'historyProgress', 'historyWarning', 'historyFrom', 'historyTo')})
                if history.get('historyAsOf'): result['asOf'] = history['historyAsOf']
                closed_trades, closed_pnl_total = _build_closed_trades(history)
                _, closed_gross_total, closed_fee_totals = _closed_pnl_summary(closed_trades)
                result["historyScope"] = history.get("historyScope", "")
                result["closedTrades"] = closed_trades
                if row['exchange'] == 'BINANCE':
                    for trade, raw in zip(closed_trades, sorted(history.get('list') or [], key=lambda item: _decimal_or_zero(item.get('updatedTime') or item.get('createdTime')), reverse=True)):
                        market_net, market_fee = _market_net(raw, bnb_usdt)
                        trade['netPnlMarketUsdt'] = market_net
                        trade['feeMarketUsdt'] = market_fee
                database = getattr(self._grids, 'database', None)
                if database is not None:
                    from .grid_cell_reports import attach_cell_pairs
                    attach_cell_pairs(database, row, closed_trades, client)
                result["closedTradesPnlUsdt"] = None if history.get("historyStatus") == "LOADING" else closed_pnl_total
                result["closedTradesGrossPnlUsdt"] = closed_gross_total
                result["closedTradesFeeByAsset"] = closed_fee_totals
            else:
                raise ValueError(f"Unsupported dashboard section: {section}")
            if row['exchange'] == 'BINANCE' and getattr(client, '_dashboard_as_of', None):
                result['asOf'] = client._dashboard_as_of
        if section != "summary":
            self._annotate(
                user_id,
                row,
                result,
                include_closed_order_ids=section == "closed-trades",
            )
        if section == "positions":
            result.pop("openOrders", None)
        return result

    def test_connection(self, user_id: str, connection_id: str | None = None) -> dict[str, Any]:
        row, key, secret = self._connection(user_id, connection_id)
        try:
            with self._client(row, key, secret) as client:
                wallet = client.wallet_balance()
            build_dashboard(wallet, {"list": []}, {"list": []}, {"list": []})
        except BybitError as exc:
            if not str(exc).startswith('Reconnection required.'):
                self._profiles.mark_exchange_verification(user_id, "error", str(row["id"]))
            raise
        self._profiles.mark_exchange_verification(user_id, "ok", str(row["id"]))
        return {"ok": True, "status": "ok"}

    def load(self, user_id: str, connection_id: str) -> dict[str, Any]:
        row, key, secret = self._connection(user_id, connection_id)
        with self._client(row, key, secret) as client:
            try:
                tickers = client.tickers()
            except BybitError:
                tickers = {"list": []}
            dashboard = build_dashboard(
                client.wallet_balance(),
                client.positions(),
                client.open_orders(),
                client.closed_pnl(),
                tickers,
            )
        dashboard["exchangeAccount"] = {
            **self._exchange_account(row),
        }
        return self._annotate(
            user_id, row, dashboard, include_closed_order_ids=True,
        )
