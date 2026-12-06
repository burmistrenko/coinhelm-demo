from __future__ import annotations

from .grid_automation import allowed, supplementary_entry_allowed

import time
import threading
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any
from psycopg.types.json import Jsonb

from .calculator import protection_prices
from .binance_facts import BinanceFactsRepository
from .exchange.binance_stream import ExchangePrivateStreamSupervisor, trade_from_event
from .exchange.interface import ExchangeAdapter, adapter_type, watch_connection
from .exchange.binance_futures import BinanceFuturesClient, BinanceMarketClient
from .config import AppConfig
from .database import Database
from .dashboard import ExchangeConnectionError
from .exchange.bybit import BybitClient, BybitError, account_margin_mode
from .exchange.bybit_stream import (
    BybitPrivateEvent,
    BybitPrivateStreamSupervisor,
    PrivateStreamAccount,
)
from .grid_geometry import buy_count
from .grid_flexible_policy import apply_flexible_policy
from .models import MultiGridConfigRequest
from .multi_grid import MultiGridService, _snap_down, _snap_up, _close_floor, rebase_symbol_plan
from .grid_ledger import Scope, integer, normalize_execution, number, source_sell_floor

LONG_WAIT_PREFIX = 'Waiting for the exchange to confirm the source BUY; the SELL stays at its previous price, the recalculation will repeat: '
from .grid_liquidation import confirmed_liquidation
from .grid_buy_pause import GridBuyPause
from .grid_budget_margin import allocate_budget_margin
from .repositories import GridRepository, ProfileRepository
from .security import SecurityService


ZERO = Decimal("0")
ACTIVE_ORDER_STATUSES = {
    "SUBMITTED", "NEW", "PARTIALLY_FILLED", "WAITING_POST_ONLY", "FILLED_PNL_PENDING", "SUBMISSION_UNCERTAIN",
}
RECONCILABLE_ORDER_STATUSES = ACTIVE_ORDER_STATUSES | {"CANCEL_REQUESTED"}
TERMINAL_SYMBOL_STATUSES = {"STOPPED", "STOPPED_BY_SL", "ERROR"}
SESSION_PROTECTION_ACTIONABLE_STATUSES = {"RUNNING", "POSITION_ONLY"}


class GridActivationBlocked(ValueError):
    """The entered position is protected, but Grid cells must not be created."""


class GridPositionNotVisible(GridActivationBlocked):
    """The entry filled, but the fresh position snapshot is already flat."""


class LiveTradingDisabled(GridActivationBlocked):
    """A non-reduce-only LIVE order was refused by the server safety switch."""


def _text(value: Any) -> str:
    return format(Decimal(str(value)), "f")


def _bybit_margin_text(value: Any) -> str:
    rounded = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
    if rounded <= ZERO:
        raise RuntimeError("The amount of additional margin after rounding must be greater than zero.")
    text = format(rounded, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _confirmed_closed_pnl(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _close_fact_state(row: dict[str, Any] | None) -> tuple[str, Decimal | None]:
    """Separate an exact exchange fill from its optional USDT NET value."""
    if not row:
        return "FILLED_PNL_PENDING", None
    pnl = _confirmed_closed_pnl(row.get("closedPnl"))
    if pnl is not None:
        return "FILLED", pnl
    gross = _confirmed_closed_pnl(row.get("grossPnlUsdt"))
    if gross is not None and str(row.get("pnlStatus") or "") == "NET_UNCONFIRMED":
        return "FILLED_NET_UNCONFIRMED", None
    return "FILLED_PNL_PENDING", None


def _size(position: dict[str, Any] | None) -> Decimal:
    return Decimal(str((position or {}).get("size") or "0"))


def _margin_mode_change_blocker(
    positions: list[dict[str, Any]], open_orders: list[dict[str, Any]],
) -> str | None:
    if any(_size(position) > ZERO for position in positions):
        return "Margin mode change blocked: there is an open position on Bybit."
    if open_orders:
        return "Margin mode change blocked: there are open orders on Bybit."
    return None


def _remaining_order_quantity(order: dict[str, Any]) -> Decimal:
    leaves = order.get("leavesQty")
    if leaves not in (None, ""):
        return max(ZERO, Decimal(str(leaves)))
    return max(
        ZERO,
        Decimal(str(order.get("qty") or "0"))
        - Decimal(str(order.get("cumExecQty") or "0")),
    )


def _final_take_profit_quantity(
    position_quantity: Any, reserved_sell_orders: list[dict[str, Any]],
) -> Decimal:
    """Return inventory not already reserved by live Grid SELL cells."""
    from .grid_final_tp import residual_quantity
    return residual_quantity(position_quantity,[_remaining_order_quantity(o) for o in reserved_sell_orders])


def _exchange_datetime(value: Any) -> datetime | None:
    try:
        milliseconds = int(value)
    except (TypeError, ValueError):
        return None
    if milliseconds <= 0:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, tz=timezone.utc)


def _safe_sell_target(
    symbol_row: dict[str, Any], requested_price: Any, *, source_floor: Any, tick_size: Any,
) -> tuple[Decimal, bool]:
    """Snap the actual source-BUY floor; position average is not an input."""
    if tick_size in (None, ""):
        raise ValueError("Fresh tick size is required for a Grid SELL.")
    requested = number(requested_price, "planned price")
    floor = number(source_floor, "source floor")
    tick = number(tick_size, "tick size")
    take_profit = number(symbol_row["take_profit_price"], "take profit")
    if min(requested, floor, tick, take_profit) <= ZERO:
        raise ValueError("Grid SELL prices and tick size must be positive.")
    target = _snap_up(max(requested, floor), tick)
    return target, target <= take_profit


def _strategy_sell_floor(symbol: dict[str, Any], source_floor: Any, average: Any) -> Decimal:
    floor = number(source_floor, "source floor")
    strategy = symbol.get("sell_strategy", "POSITION_AVERAGE")
    if strategy == "SOURCE_PAIRS_V1":
        if floor <= ZERO:
            raise ValueError("Invalid source-pair floor.")
        return floor
    if strategy != "POSITION_AVERAGE":
        raise ValueError("Unknown Grid SELL strategy.")
    avg = number(average, "position average")
    qty = number(symbol["quantity_per_cell"], "cell quantity")
    net = number(symbol["min_net_profit_usdt"], "minimum NET")
    taker = number(symbol["taker_fee_rate"], "taker fee")
    maker = number(symbol["maker_fee_rate"], "maker fee")
    if avg <= ZERO or qty <= ZERO or net < ZERO or not ZERO <= taker < 1 or not ZERO <= maker < 1:
        raise ValueError("Invalid average-strategy SELL inputs.")
    average_floor = _close_floor(avg, qty, net, taker, maker)
    return average_floor


def _maker_take_profit_price(
    direction: str, requested_price: Any, orderbook: dict[str, Any],
) -> Decimal:
    requested = Decimal(str(requested_price))
    if direction == "LONG":
        asks = orderbook.get("a") or []
        if not asks:
            raise BybitError("Bybit order book has no ask for maker Take Profit")
        return max(requested, Decimal(str(asks[0][0])))
    bids = orderbook.get("b") or []
    if not bids:
        raise BybitError("Bybit order book has no bid for maker Take Profit")
    return min(requested, Decimal(str(bids[0][0])))




ENTRY_STATUSES = ('STARTING', 'ENTERING')
ENTRY_SERVES = 3  # most times one entering coin is served in a single pass
# Demo only: run states in which a STARTING symbol may receive a fresh ENTRY.
DEMO_START_RUN_STATUSES = ('STARTING',)
DEMO_ENTRY_RUN_STATUSES = ('STARTING', 'RUNNING')


def _entry_first(database, run, symbols):
    """on Demo a coin that is entering is served first,
    and a coin added while the pass is running is served after the current coin, not a full circle later.
    Live keeps the alphabetical order until the owner says yes."""
    if run.get('trading_mode') not in ('DEMO', 'LIVE'):  # Demo and Live
        yield from symbols
        return
    done = set()
    serves = {}
    queue = [s for s in symbols if s['status'] in ENTRY_STATUSES] + [s for s in symbols if s['status'] not in ENTRY_STATUSES]
    while queue:
        symbol = queue.pop(0)
        name = symbol['symbol']
        if name in done:
            continue
        serves[name] = serves.get(name, 0) + 1
        if serves[name] >= ENTRY_SERVES or symbol['status'] not in ENTRY_STATUSES:
            done.add(name)
        yield symbol
        with database.connect() as connection:
            fresh = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND status IN ('STARTING', 'ENTERING') ORDER BY symbol",
                (run['id'],),
            ).fetchall()
        urgent = [row for row in fresh if row['symbol'] not in done and row['symbol'] not in serves]
        if urgent:
            queue = urgent + [row for row in queue if row['symbol'] not in {u['symbol'] for u in urgent}]
        # a coin that is still entering
        # comes back after ONE other coin instead of after the whole pass, at most ENTRY_SERVES times per pass.
        again = [row for row in fresh if row['symbol'] == name and name not in done
                 and name not in {q['symbol'] for q in queue}]
        if again and queue:
            queue.insert(1, again[0])


def _entry_tickers(client, symbol):
    """the entry read prices of every coin on the exchange
    (24h ticker + mark for all symbols, 3.5 s); the coin's own prices are enough. Live unchanged."""
    if getattr(client, '_pass_memo', None) is not None and callable(getattr(client, 'tickers_for_symbols', None)):
        return client.tickers_for_symbols([symbol])
    return client.tickers()


def _protection_matches(worker, client, symbol, rebased):
    try:
        worker._confirm_position_protection(client, symbol, Decimal(str(rebased["takeProfitPrice"] or "0")),
                                            Decimal(str(rebased["stopLossPrice"] or "0")))
        return True
    except BybitError:
        return False


def _waiting_reason(database, order_id, text):
    """the same proof.waitingReason as SHORT/Neutral orders, shown in the card."""
    try:
        with database.connect() as connection:
            connection.execute(
                """UPDATE grid_orders SET proof = COALESCE(proof, '{}'::jsonb) || %s
                   WHERE id = %s AND status = 'WAITING_POST_ONLY'
                     AND (proof IS NULL OR proof->>'waitingReason' IS DISTINCT FROM %s)""",
                (Jsonb({'waitingReason': text}), order_id, text),
            )
    except Exception:  # display only: a missing reason never changes trading
        import logging
        logging.getLogger(__name__).warning('waiting_reason_not_saved order=%s', order_id)

def _set_pass_memo(client, memo):
    """per-coin read memo on exchange clients that support it (Demo)."""
    try:
        client._pass_memo = memo
    except AttributeError:
        pass

class GridWorker(GridBuyPause):
    """Dedicated order executor. It is intentionally not a general orchestrator."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.database = Database(config.database)
        self.security = SecurityService(config.security)
        self.worker_id = str(uuid.uuid4())
        self._reconcile_wakeup = threading.Event()
        # Fills also wake the SHORT/Neutral thread, and the
        # (account, symbol) of the fill is processed first.
        self._neutral_wakeup = threading.Event()
        self._neutral_hints: set[tuple[str, str]] = set()
        self._neutral_hints_lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._private_streams = ExchangePrivateStreamSupervisor(
            auth_window_ms=config.exchange.recv_window_ms,
            open_timeout_seconds=config.exchange.request_timeout_seconds,
            on_event=self._on_private_event,
            on_state=self._on_private_stream_state,
        )

    def run_forever(self, poll_seconds: float = 2.0) -> None:
        heartbeat_thread = threading.Thread(
            target=self._heartbeat_forever,
            name="coinhelm-worker-heartbeat",
            daemon=True,
        )
        heartbeat_thread.start()
        from .grid_neutral import monitor_forever
        neutral_thread = threading.Thread(target=monitor_forever,args=(self,poll_seconds),
                                          name="coinhelm-neutral-demo",daemon=True)
        neutral_thread.start()
        from .completed_economics import run_forever as archive_forever
        archive_thread = threading.Thread(target=archive_forever,args=(self,poll_seconds),
                                          name='coinhelm-completed-archive',daemon=True)
        archive_thread.start()
        from .closed_trade_archive import run_forever as trades_archive_forever
        trades_archive_thread = threading.Thread(target=trades_archive_forever,args=(self,poll_seconds),
            name='coinhelm-closed-trade-archive',daemon=True)
        trades_archive_thread.start()

        try:
            while True:
                self._reconcile_wakeup.clear()
                try:
                    command = self._claim_command()
                    if command:
                        self._handle_command(command)
                    self._sync_private_streams()
                    from .position_partial_close import monitor as monitor_partial_closes
                    monitor_partial_closes(self)
                    self._monitor_runs()
                    self._backfill_kept_position_closes()
                    self._backfill_terminal_grid_pnl()
                    self._monitor_calculator_orders()
                except Exception:
                    # Individual commands and symbols persist their own errors. A
                    # transient database/network failure must not kill the worker.
                    pass
                # A private order/execution/position event wakes reconciliation
                # immediately. The existing interval remains a lossless fallback
                # across disconnects, restarts, and missed events.
                self._reconcile_wakeup.wait(poll_seconds)
        finally:
            self._shutdown_event.set()
            self._private_streams.close()
            heartbeat_thread.join(timeout=6.0)
            neutral_thread.join(timeout=6.0)
            archive_thread.join(timeout=6.0)
            trades_archive_thread.join(timeout=6.0)

    def _heartbeat_forever(self, interval_seconds: float = 5.0) -> None:
        while not self._shutdown_event.is_set():
            try:
                self._heartbeat()
            except Exception:
                # Readiness is retried independently of exchange reconciliation.
                pass
            self._shutdown_event.wait(interval_seconds)

    def _on_private_event(
        self, _connection_id: str, _event: BybitPrivateEvent,
    ) -> None:
        if _event.topic == 'ORDER_TRADE_UPDATE':
            fills = [fill for body in _event.data if (fill := trade_from_event(body)) is not None]
            if fills:
                BinanceFactsRepository(self.database).save_executions(_connection_id, fills)
        symbols = set()
        for body in _event.data or ():
            if isinstance(body, dict):
                symbol = body.get('symbol') or (body.get('o') or {}).get('s') or body.get('s')
                if symbol:
                    symbols.add(str(symbol))
        with self._neutral_hints_lock:
            self._neutral_hints.update((str(_connection_id), symbol) for symbol in symbols)
        self._neutral_wakeup.set()
        self._reconcile_wakeup.set()

    def _take_neutral_hints(self) -> set[tuple[str, str]]:
        with self._neutral_hints_lock:
            hints, self._neutral_hints = self._neutral_hints, set()
        return hints

    def _on_private_stream_state(
        self, _connection_id: str, _connected: bool, _error: str | None,
    ) -> None:
        # Connection changes also prompt a fresh REST snapshot. State and money
        # never depend on a WebSocket message having arrived successfully.
        self._reconcile_wakeup.set()

    def _active_private_stream_accounts(self) -> list[PrivateStreamAccount]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT account.*
                FROM exchange_connections AS account
                JOIN (
                    SELECT exchange_connection_id
                    FROM grid_runs
                    WHERE status IN ('STARTING', 'RUNNING', 'STOPPING')
                      AND exchange_connection_id IS NOT NULL
                    UNION
                    SELECT exchange_connection_id
                    FROM calculator_orders
                    WHERE status IN ('ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL')
                      AND exchange_connection_id IS NOT NULL
                    UNION
                    -- SHORT/Neutral fills wake their thread. Demo first;
                    -- Live accounts are added after the owner's yes.
                    SELECT n.exchange_connection_id
                    FROM neutral_grid_runs AS n
                    JOIN exchange_connections AS c ON c.id = n.exchange_connection_id
                    WHERE n.status <> 'STOPPED' AND c.trading_mode = 'DEMO'
                ) AS active
                  ON active.exchange_connection_id = account.id
                WHERE account.verification_status = 'ok'
                ORDER BY account.id
                """
            ).fetchall()
        accounts: list[PrivateStreamAccount] = []
        for row in rows:
            if row["exchange"] not in {'BYBIT','BINANCE'}:
                continue
            key = self.security.decrypt(row["api_key_ciphertext"])
            secret = self.security.decrypt(row["api_secret_ciphertext"])
            if not key or not secret:
                continue
            accounts.append(PrivateStreamAccount(
                connection_id=str(row["id"]),
                websocket_url=self.config.exchange.private_ws_url_for(
                    row["exchange"], row["trading_mode"],
                ),
                api_key=key,
                api_secret=secret,
            ))
        return accounts

    def _sync_private_streams(self) -> None:
        self._private_streams.sync(self._active_private_stream_accounts())

    def _heartbeat(self) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO grid_worker_heartbeat (singleton, worker_id, seen_at, cycle_context_worker_id, stop_context_worker_id)
                VALUES (true, %s, now(), %s, %s)
                ON CONFLICT (singleton) DO UPDATE SET worker_id = EXCLUDED.worker_id, seen_at = now(), cycle_context_worker_id = EXCLUDED.worker_id, stop_context_worker_id = EXCLUDED.worker_id
                """,
                (self.worker_id, self.worker_id, self.worker_id),
            )

    def _monitor_calculator_orders(self) -> None:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.*, EXISTS (
                    SELECT 1 FROM grid_commands g WHERE g.calculator_order_id=c.id
                    AND g.command='UPDATE_CALCULATOR_PROTECTION' AND g.status='PROCESSING'
                ) AS protection_pending FROM calculator_orders c
                WHERE status IN ('ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL')
                   OR (exchange IN ('BINANCE', 'BYBIT') AND (status = 'SUBMITTING'
                       OR (status = 'NEEDS_ATTENTION' AND exchange_order_id IS NULL
                           AND manual_close_order_link_id IS NULL)))
                ORDER BY updated_at
                """
            ).fetchall()
        for order in rows:
            try:
                with self._client(
                    str(order["user_id"]),
                    connection_id=str(order["exchange_connection_id"]) if order.get("exchange_connection_id") else None,
                ) as client:
                    self._monitor_calculator_order(client, order)
                    if getattr(client, "exchange", "BYBIT") == "BINANCE":
                        with self.database.connect() as connection:
                            fresh = connection.execute("SELECT status FROM calculator_orders WHERE id = %s", (order["id"],)).fetchone()
                        if fresh and fresh["status"] not in {"SUBMITTING", "NEEDS_ATTENTION", "ENTRY_OPEN", "ACTIVE", "CLOSING_MANUAL"}:
                            client.clear_flat_protection(str(order["symbol"]))
            except BybitError as exc:
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE calculator_orders SET error_text = %s, updated_at = now()
                        WHERE id = %s AND status IN ('ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL')
                        """,
                        (f"Temporary Bybit error; position management will retry: {exc}", order["id"]),
                    )
            except Exception as exc:
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE calculator_orders
                        SET status = 'NEEDS_ATTENTION', error_text = %s, updated_at = now()
                        WHERE id = %s
                        """,
                        (str(exc), order["id"]),
                    )

    @staticmethod
    def _history_match(client: BybitClient, order: dict[str, Any], link_key: str) -> dict[str, Any] | None:
        link = str(order.get(link_key) or "")
        if not link:
            return None
        rows = client.order_history(str(order["symbol"]), link).get("list") or []
        return next((row for row in rows if row.get("orderLinkId") == link), None)

    def _monitor_calculator_order(self, client: BybitClient, order: dict[str, Any]) -> None:
        if not order.get('id') or not order.get('exchange_connection_id'):
            return  # Unscoped/uncertain records cannot authorize position adoption.
        from .position_partial_close import locked
        with locked(self.database,order['exchange_connection_id'],str(order['id'])):
            self._monitor_calculator_order_locked(client,order)

    def _monitor_calculator_order_locked(self, client: BybitClient, order: dict[str, Any]) -> None:
        symbol = str(order["symbol"])
        inputs = order["input_payload"]
        entry = None
        if order.get("status") in {"SUBMITTING", "NEEDS_ATTENTION"}:
            if order.get("exchange_order_id") or order.get("manual_close_order_link_id"):
                return
            entry = self._history_match(client, order, "order_link_id") or {}
            if not entry.get("orderId"):
                return
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE calculator_orders SET exchange_order_id = %s, status = 'ENTRY_OPEN', error_text = NULL, updated_at = now() WHERE id = %s",
                    (str(entry["orderId"]), order["id"]),
                )
            order = {**order, "exchange_order_id": str(entry["orderId"]), "status": "ENTRY_OPEN"}
        positions = client.position(symbol).get("list") or []
        position = next(
            (row for row in positions if row.get("symbol") == symbol and _size(row) > ZERO),
            None,
        )
        policy = (order.get("quote_payload") or {}).get("positionProtection") or {}
        blocked_protection = set()
        if order.get("protection_pending"):
            from .calculator_protection import reconcile_protection
            policy, blocked_protection = reconcile_protection(self, client, order, position)
        if entry is None:
            entry = self._history_match(client, order, "order_link_id") or {}
        entry_status = str(entry.get("orderStatus") or "")
        cumulative_fill = Decimal(str(entry.get("cumExecQty") or "0"))
        previously_filled = Decimal(str(order.get("filled_quantity") or "0"))

        if order.get("status") == "CLOSING_MANUAL":
            manual = self._history_match(client, order, "manual_close_order_link_id") or {}
            manual_status = str(manual.get("orderStatus") or "")
            if position is not None:
                if manual_status in {"Cancelled", "Rejected", "Deactivated"}:
                    raise RuntimeError(
                        "The Calculator Market close did not fill; another check is required."
                    )
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE calculator_orders
                        SET manual_close_exchange_order_id = COALESCE(%s, manual_close_exchange_order_id),
                            error_text = NULL, updated_at = now()
                        WHERE id = %s
                        """,
                        (manual.get("orderId"), order["id"]),
                    )
                return
            for order_id in (
                order.get("exchange_order_id"), order.get("take_profit_exchange_order_id"),
            ):
                if not order_id:
                    continue
                try:
                    client.cancel_order(symbol, order_id=str(order_id))
                except BybitError:
                    pass
            close_order_id = str(
                manual.get("orderId") or order.get("manual_close_exchange_order_id") or ""
            )
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE calculator_orders
                    SET status = 'COMPLETED_MANUAL', completed_at = now(),
                        final_close_order_id = COALESCE(%s, final_close_order_id),
                        error_text = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (close_order_id or None, order["id"]),
                )
            return

        if position is not None:
            expected_side = "Buy" if order["direction"] == "LONG" else "Sell"
            if position.get("side") and position.get("side") != expected_side:
                raise RuntimeError("The position side does not match the Calculator order.")
            quantity = _size(position)
            average_entry = Decimal(str(position.get("avgPrice") or "0"))
            if average_entry <= ZERO:
                raise RuntimeError("Bybit did not return the average price of the Calculator position.")
            instruments = client.instrument_info(symbol).get("list") or []
            instrument = next((row for row in instruments if row.get("symbol") == symbol), None)
            tick_size = ((instrument or {}).get("priceFilter") or {}).get("tickSize")
            if tick_size in (None, ""):
                raise RuntimeError("Bybit did not return the price step to protect the Calculator.")
            tick = Decimal(str(tick_size))
            if inputs.get("takeProfitPct") is not None and inputs.get("stopLossPct") is not None:
                take_profit, stop_loss = protection_prices(
                    str(order["direction"]), average_entry, tick,
                    Decimal(str(inputs["takeProfitPct"])), Decimal(str(inputs["stopLossPct"])),
                )
            else:
                # Compatibility for orders created before percentage-based protection.
                take_profit = Decimal(str(inputs["takeProfit"]))
                stop_loss = Decimal(str(inputs["stopLoss"]))
            if "takeProfit" in policy:
                take_profit = Decimal(policy["takeProfit"])
            if "stopLoss" in policy:
                stop_loss = Decimal(policy["stopLoss"])
            previous_average = Decimal(str(order.get("active_entry_price") or "0"))
            average_changed = previous_average != average_entry
            current_stop = Decimal(str(position.get("stopLoss") or "0"))
            if "stopLoss" not in blocked_protection and stop_loss is not None and current_stop != stop_loss:
                if "stopLoss" in policy:
                    client.set_trading_stop(symbol, stop_loss=_text(stop_loss) if stop_loss else None)
                else:
                    client.set_trading_stop(symbol, take_profit=None, stop_loss=_text(stop_loss))
            if "takeProfit" not in blocked_protection:
                if "takeProfit" in policy:
                    self._ensure_calculator_take_profit(client, order, quantity, take_profit, fixed_price=True)
                else:
                    self._ensure_calculator_take_profit(client, order, quantity, take_profit, force_replace=average_changed)
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE calculator_orders
                    SET status = 'ACTIVE', filled_quantity = GREATEST(filled_quantity, %s),
                        active_entry_price = %s, active_stop_loss_price = %s,
                        error_text = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (quantity, average_entry, None if stop_loss == ZERO else stop_loss, order["id"]),
                )
            return

        had_fill = previously_filled > ZERO or cumulative_fill > ZERO
        if had_fill:
            if entry_status not in {"Filled", "Cancelled", "Rejected", "Deactivated"}:
                try:
                    client.cancel_order(symbol, order_id=str(order.get("exchange_order_id") or ""))
                except BybitError:
                    pass
            tp = self._history_match(client, order, "take_profit_order_link_id") or {}
            if order.get("take_profit_exchange_order_id") and tp.get("orderStatus") not in {
                "Filled", "Cancelled", "Rejected", "Deactivated",
            }:
                try:
                    client.cancel_order(
                        symbol, order_id=str(order["take_profit_exchange_order_id"]),
                    )
                except BybitError:
                    pass
            outcome = "COMPLETED_TP" if tp.get("orderStatus") == "Filled" else "COMPLETED_SL"
            final_close_order_id = (
                str(tp.get("orderId") or order.get("take_profit_exchange_order_id") or "")
                if outcome == "COMPLETED_TP" else ""
            )
            if outcome == "COMPLETED_SL":
                created_ms = int(order["created_at"].timestamp() * 1000)
                history = client.order_history(symbol).get("list") or []
                stop_order = max(
                    (
                        row for row in history
                        if row.get("orderStatus") == "Filled"
                        and row.get("stopOrderType") in {"StopLoss", "PartialStopLoss"}
                        and int(row.get("createdTime") or 0) >= created_ms
                    ),
                    key=lambda row: int(row.get("updatedTime") or row.get("createdTime") or 0),
                    default=None,
                )
                if stop_order:
                    final_close_order_id = str(stop_order.get("orderId") or "")
                else:
                    outcome = "CLOSED_EXTERNALLY"
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE calculator_orders
                    SET status = %s, take_profit_status = %s, completed_at = now(),
                        final_close_order_id = %s,
                        error_text = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (
                        outcome, str(tp.get("orderStatus") or ""),
                        final_close_order_id or None, order["id"],
                    ),
                )
            return

        if entry_status in {"Cancelled", "Rejected", "Deactivated"}:
            reject_reason = str(entry.get("rejectReason") or "")
            cancel_type = str(entry.get("cancelType") or "")
            if reject_reason == "EC_PostOnlyWillTakeLiquidity":
                cancellation_message = "Bybit canceled the PostOnly entry: the order would immediately take liquidity as a taker (EC_PostOnlyWillTakeLiquidity)."
            elif cancel_type == "CancelByUser" or (
                order.get("entry_cancel_requested_at")
                and cancel_type in {"", "UNKNOWN"}
                and reject_reason in {"", "EC_NoError"}
            ):
                cancellation_message = (
                    "The Calculator entry was canceled by the user on the Dashboard."
                    if order.get("entry_cancel_requested_at")
                    else "The Calculator entry was canceled by the user on Bybit (CancelByUser)."
                )
            else:
                reasons = []
                if reject_reason not in {"", "EC_NoError"}:
                    reasons.append(f"rejectReason={reject_reason}")
                if cancel_type not in {"", "UNKNOWN"}:
                    reasons.append(f"cancelType={cancel_type}")
                detail = "; ".join(reasons) or "the exact reason is not specified by the exchange"
                cancellation_message = f"Entry was not filled. Bybit status: {entry_status}; {detail}."
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE calculator_orders
                    SET status = 'ENTRY_CANCELLED', error_text = %s, completed_at = now(), updated_at = now()
                    WHERE id = %s
                    """,
                    (cancellation_message, order["id"]),
                )

    def _ensure_calculator_take_profit(
        self, client: BybitClient, order: dict[str, Any], position_quantity: Decimal,
        requested_price: Decimal, *, force_replace: bool = False, fixed_price: bool = False,
    ) -> None:
        from .position_partial_close import reservation
        pending_partial = reservation(self.database,order['exchange_connection_id'],order['symbol'])
        position_quantity = max(ZERO,position_quantity-pending_partial)
        current = self._history_match(client, order, "take_profit_order_link_id") or {}
        current_status = str(current.get("orderStatus") or "")
        if order.get("take_profit_status") == "SUBMISSION_UNCERTAIN" and not current.get("orderId"):
            return
        if current.get("orderId") and current.get("orderId") != order.get("take_profit_exchange_order_id"):
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE calculator_orders SET take_profit_exchange_order_id = %s, take_profit_status = %s, updated_at = now() WHERE id = %s",
                    (str(current["orderId"]), current_status, order["id"]),
                )
            order = {**order, "take_profit_exchange_order_id": str(current["orderId"])}
        recorded_quantity = Decimal(str(order.get("take_profit_quantity") or "0"))
        if not current_status and order.get("take_profit_exchange_order_id"):
            open_rows = client.open_orders_for_symbol(str(order["symbol"])).get("list") or []
            current = next(
                (
                    row for row in open_rows
                    if row.get("orderId") == order["take_profit_exchange_order_id"]
                    or row.get("orderLinkId") == order.get("take_profit_order_link_id")
                ),
                {},
            )
            current_status = str(current.get("orderStatus") or "")
        if (
            not force_replace
            and current_status in {"New", "PartiallyFilled", "Untriggered"}
            and recorded_quantity == position_quantity
            and (not fixed_price or Decimal(str(current.get("price") or "0")) == requested_price)
        ):
            return
        if fixed_price:
            maker_price = _maker_take_profit_price(
                str(order["direction"]), requested_price,
                client.orderbook(str(order["symbol"]), limit=1),
            )
            if maker_price != requested_price:
                return  # Keep an existing order while the configured fixed price cannot rest.
        if order.get("take_profit_exchange_order_id") and current_status not in {
            "Filled", "Cancelled", "Rejected", "Deactivated",
        }:
            # Durable cancel-before-replace, including partial-close preparation.
            # Losing a cancellation response must not create a second TP or send
            # the same cancellation again on the next monitoring pass.
            with self.database.connect() as connection:
                claimed = connection.execute("""UPDATE calculator_orders SET take_profit_status='CANCEL_REQUESTED'
                    WHERE id=%s AND take_profit_exchange_order_id=%s
                    AND take_profit_status IS DISTINCT FROM 'CANCEL_REQUESTED' RETURNING id""",
                    (order['id'],str(order['take_profit_exchange_order_id']))).fetchone()
            if claimed:
                try:
                    client.cancel_order(str(order['symbol']),order_id=str(order['take_profit_exchange_order_id']))
                except BybitError:
                    pass
            cancelled = self._history_match(client,order,'take_profit_order_link_id') or {}
            if (str(cancelled.get('orderId')) != str(order['take_profit_exchange_order_id'])
                    or cancelled.get('orderStatus') not in {'Cancelled','Rejected','Deactivated'}):
                return
            positions = client.position(str(order["symbol"])).get("list") or []
            live = next(
                (row for row in positions if row.get("symbol") == order["symbol"] and _size(row) > ZERO),
                None,
            )
            if live is None:
                return
            position_quantity = max(ZERO,_size(live)-pending_partial)

        positions = client.position(str(order["symbol"])).get("list") or []
        live = next(
            (row for row in positions if row.get("symbol") == order["symbol"] and _size(row) > ZERO),
            None,
        )
        if live is None:
            return
        position_quantity = max(ZERO,_size(live)-pending_partial)
        if position_quantity <= ZERO:
            return

        price = requested_price if fixed_price else _maker_take_profit_price(
            str(order["direction"]), requested_price,
            client.orderbook(str(order["symbol"]), limit=1),
        )
        revision = int(order.get("take_profit_revision") or 0) + 1
        compact_id = str(order["id"]).replace("-", "")[:24]
        link = f"chctp{compact_id}{revision:03d}"[:36]
        side = "Sell" if order["direction"] == "LONG" else "Buy"
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE calculator_orders SET take_profit_order_link_id = %s, take_profit_exchange_order_id = NULL, take_profit_quantity = %s, take_profit_status = 'SUBMISSION_UNCERTAIN', take_profit_price = %s, take_profit_revision = %s, updated_at = now() WHERE id = %s",
                (link, position_quantity, price, revision, order["id"]),
            )
        try:
            result = client.place_order(
                symbol=str(order["symbol"]), side=side, order_type="Limit",
                quantity=_text(position_quantity), price=_text(price),
                order_link_id=link, time_in_force="PostOnly", reduce_only=True,
            )
        except BybitError as exc:
            if getattr(exc, 'not_sent', False):
                with self.database.connect() as connection:
                    connection.execute("UPDATE calculator_orders SET take_profit_status='WAITING_POST_ONLY',error_text=%s,updated_at=now() WHERE id=%s",(str(exc),order['id']))
                return
            history = client.order_history(str(order["symbol"]), link).get("list") or []
            existing = next((row for row in history if row.get("orderLinkId") == link), None)
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE calculator_orders
                    SET take_profit_order_link_id = %s, take_profit_exchange_order_id = %s,
                        take_profit_quantity = %s, take_profit_status = %s,
                        take_profit_price = %s, take_profit_revision = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (
                        link, (existing or {}).get("orderId"), position_quantity,
                        str((existing or {}).get("orderStatus") or ("SUBMISSION_UNCERTAIN" if not exc.rejected else "WAITING_POST_ONLY")),
                        price, revision, order["id"],
                    ),
                )
            return
        if not result.get("orderId"):
            return
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE calculator_orders
                SET take_profit_order_link_id = %s, take_profit_exchange_order_id = %s,
                    take_profit_quantity = %s, take_profit_status = 'SUBMITTED',
                    take_profit_price = %s, take_profit_revision = %s, updated_at = now()
                WHERE id = %s
                """,
                (link, result.get("orderId"), position_quantity, price, revision, order["id"]),
            )

    def _claim_command(self) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM grid_commands
                WHERE status = 'PENDING' OR (status = 'PROCESSING' AND command = 'RESUME_BUYS'
                    AND policy_cycle_generation IS NOT NULL)
                  OR (status='PROCESSING' AND command='ADD_MARGIN' AND margin_transfer_state='ACCEPTED')
                  OR (status='PROCESSING' AND command='UPDATE_PROTECTION' AND EXISTS (
                      SELECT 1 FROM grid_run_symbols s WHERE s.run_id=grid_commands.run_id
                      AND s.symbol=grid_commands.symbol AND s.status='POSITION_ONLY'
                      AND s.retained_native_tp_enabled=true))
                ORDER BY id
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """
            ).fetchone()
            if row:
                connection.execute(
                    "UPDATE grid_commands SET status = 'PROCESSING' WHERE id = %s",
                    (row["id"],),
                )
            return row

    def _finish_command(self, command_id: int, error: str | None = None) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_commands
                SET status = %s, error_text = %s, processed_at = now()
                WHERE id = %s
                """,
                ("ERROR" if error else "DONE", error, command_id),
            )

    def _credentials(
        self, user_id: str, *, connection_id: str | None = None, run_id: str | None = None,
    ) -> tuple[dict[str, Any], str, str, str]:
        if run_id and not connection_id:
            with self.database.connect() as connection:
                run = connection.execute(
                    "SELECT exchange_connection_id FROM grid_runs WHERE id = %s AND user_id = %s",
                    (run_id, user_id),
                ).fetchone()
            connection_id = str(run["exchange_connection_id"]) if run and run.get("exchange_connection_id") else None
        profile = ProfileRepository(self.database).exchange_connection(user_id, connection_id)
        if not profile:
            raise RuntimeError("Exchange connection not found.")
        base_url = self.config.exchange.base_url_for(profile["exchange"], profile["trading_mode"])
        key = self.security.decrypt(profile["api_key_ciphertext"])
        secret = self.security.decrypt(profile["api_secret_ciphertext"])
        if not key or not secret:
            raise RuntimeError("Exchange keys are not filled in.")
        return profile, base_url, key, secret

    def _client(
        self, user_id: str, *, connection_id: str | None = None, run_id: str | None = None,
    ) -> ExchangeAdapter:
        profile, base_url, key, secret = self._credentials(
            user_id, connection_id=connection_id, run_id=run_id,
        )
        extra = {'execution_sink': BinanceFactsRepository(self.database).sink(str(profile['id']))} if profile['exchange']=='BINANCE' else {}
        client = adapter_type(profile["exchange"], bybit=BybitClient, binance=BinanceFuturesClient)(
            base_url=base_url, api_key=key, api_secret=secret,
            timeout_seconds=self.config.exchange.request_timeout_seconds,
            recv_window_ms=self.config.exchange.recv_window_ms,
            **extra,
        )
        from .grid_neutral_portfolio import bind_wallet
        watch_connection(client, self.database, profile)
        return bind_wallet(client, self.database, str(profile['id']))

    def _assert_new_live_exposure_enabled(self, run_id: Any) -> None:
        with self.database.connect() as connection:
            run = connection.execute(
                """
                SELECT run.trading_mode, account.live_trading_enabled
                FROM grid_runs AS run
                JOIN exchange_connections AS account
                  ON account.id = run.exchange_connection_id
                WHERE run.id = %s
                """,
                (run_id,),
            ).fetchone()
        if not run:
            raise RuntimeError("Grid session for checking LIVE mode was not found.")
        if (
            str(run["trading_mode"]) == "LIVE"
            and not bool(run.get("live_trading_enabled", False))
        ):
            raise LiveTradingDisabled(
                "LIVE trading is disabled in the account settings; no new position exposure was opened."
            )

    def _handle_command(self, command: dict[str, Any]) -> None:
        if command.get('run_id') or command.get('calculator_order_id'):
            # Same run lock as monitoring: commands and admission cannot race
            # another worker's reconciliation. Never hold a row lock over HTTP.
            with self.database.connect() as lock_connection:
                locked = lock_connection.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked',
                    (str(command.get('run_id') or command['calculator_order_id']),)).fetchone()['locked']
                if not locked:
                    with self.database.connect() as connection:
                        connection.execute("UPDATE grid_commands SET status='PENDING' WHERE id=%s AND status='PROCESSING'",
                            (command['id'],))
                    return
                with self.database.connect() as connection:
                    current = connection.execute('SELECT status FROM grid_commands WHERE id=%s',
                        (command['id'],)).fetchone()
                if not current or current['status'] not in {'PENDING','PROCESSING'}:
                    return
                self._handle_command_locked(command)
        else:
            self._handle_command_locked(command)

    def _handle_command_locked(self, command: dict[str, Any]) -> None:
        try:
            name = command["command"]
            if name == "CANCEL_ORDER":
                self._cancel_dashboard_order(command)
            elif name == "CLOSE_CALCULATOR_POSITION":
                self._close_calculator_position(command)
            elif name == "UPDATE_CALCULATOR_PROTECTION":
                from .calculator_protection import apply_protection
                apply_protection(self, command)
                return
            elif name == "SET_MARGIN_MODE":
                self._set_margin_mode(command)
            elif name == "START":
                self._start_run(str(command["run_id"]), str(command["user_id"]))
            elif name == "START_SYMBOL":
                with self.database.connect() as connection:
                    row = connection.execute(
                        "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                        (command["run_id"], command["symbol"]),
                    ).fetchone()
                if not row:
                    raise RuntimeError("A new coin was not found in the session.")
                with self.database.connect() as connection:
                    start_run = connection.execute(
                        "SELECT trading_mode, status, stop_requested FROM grid_runs WHERE id = %s",
                        (command["run_id"],),
                    ).fetchone()
                if start_run and str(start_run.get("trading_mode")) == "DEMO":
                    self._start_demo_symbol(str(command["run_id"]), str(command["user_id"]), row["symbol"])
                else:
                    # Live/legacy START_SYMBOL is intentionally unchanged.
                    with self._client(str(command["user_id"]), run_id=str(command["run_id"])) as client:
                        self._enter_symbol(client, row)
            elif name == "STOP_ALL":
                self._stop_all(command)
            elif name in {"STOP_SYMBOL", "CLOSE_POSITION"}:
                if name == 'STOP_SYMBOL' and command.get('stop_request_id'):
                    GridRepository(self.database).validate_symbol_action_request(command)
                self._stop_symbol(command, keep_position=False)
            elif name == "KEEP_POSITION":
                if command.get('stop_request_id'):
                    GridRepository(self.database).validate_symbol_action_request(command)
                self._stop_symbol(command, keep_position=True)
            elif name == "RESTART_SYMBOL":
                # a UUID-backed Demo RESTART must still match its captured
                # run/generation/revision before any native client is opened. Legacy
                # (no request UUID) Live RESTART follows the unchanged path.
                if command.get('stop_request_id'):
                    GridRepository(self.database).validate_symbol_action_request(command)
                self._restart_symbol(command)
            elif name in {"STOP_AFTER_CYCLE", "RESUME_CYCLES"}:
                self._set_cycle_policy(command, enabled=name == "STOP_AFTER_CYCLE")
            elif name in {"PAUSE_BUYS", "RESUME_BUYS"}:
                if not self._set_buy_policy(command, paused=name == "PAUSE_BUYS"):
                    return
            elif name == "ADD_MARGIN":
                self._add_margin(command)
            elif name == "UPDATE_PROTECTION":
                if command.get('protection_request_id'):
                    # Demo identity only: under the run lock and before any native
                    # client, the original command must still match its bound account/run/symbol/
                    # generation and prices, the run must have no stop intent (STOPPING/
                    # stop_requested), the coin must not be stopping/restarting, and no competing
                    # command for the coin may have run since admission. Legacy commands (no
                    # identity, incl. Live) skip this and keep their exact dispatch.
                    protection_requests = GridRepository(self.database)
                    protection_requests.validate_protection_request(command)
                    # Durable, committed marker BEFORE the unchanged native engine: from here on a
                    # failure is recorded as UNCONFIRMED (never as "nothing sent") and holds new
                    # TP/SL intents and new Demo exposure for this coin on this Demo account (any
                    # run, also after this run ends). No replay, no extra command.
                    protection_requests.enter_protection_native(command)
                if self._update_position_protection(command) is False:
                    return
            self._finish_command(command["id"])
        except Exception as exc:
            if command.get('command') == 'ADD_MARGIN' and command.get('margin_request_id'):
                from .grid_margin_requests import MarginCommandTerminal
                if isinstance(exc, MarginCommandTerminal):
                    # Demo identity only: the durable original is already terminal; a stale
                    # snapshot never revives or rewrites it (no native call happened). Legacy/Live unchanged.
                    return
            if command.get('command')=='UPDATE_PROTECTION' and isinstance(exc,BybitError) and not exc.rejected:
                with self.database.connect() as connection:
                    pending=connection.execute('SELECT status,native_tp_state FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                        (command['run_id'],command['symbol'])).fetchone()
                if pending and pending['status']=='POSITION_ONLY' and (pending.get('native_tp_state') or {}).get('status') in {'VERIFYING','CANCELLING'}:
                    return  # Persisted uncertain native action reconciles; never report a false failure or replay.
            if command.get('command') == 'UPDATE_PROTECTION' and command.get('protection_request_id'):
                # Demo identity only: ERROR with its durable native outcome — NOT_SENT only
                # for a refusal before engine entry, otherwise UNCONFIRMED. Legacy/Live unchanged below.
                GridRepository(self.database).finish_protection_request_error(command, str(exc))
                return
            if command.get("command") == "CLOSE_CALCULATOR_POSITION" and command.get("calculator_order_id"):
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE calculator_orders
                        SET status = 'NEEDS_ATTENTION', error_text = %s, updated_at = now()
                        WHERE id = %s AND status = 'CLOSING_MANUAL'
                        """,
                        (str(exc), command["calculator_order_id"]),
                    )
            self._finish_command(command["id"], str(exc))

    def _set_margin_mode(self, command: dict[str, Any]) -> None:
        desired = str(command.get("margin_mode") or "")
        connection_id = str(command.get("exchange_connection_id") or "")
        user_id = str(command["user_id"])
        if desired not in {"REGULAR_MARGIN", "ISOLATED_MARGIN"} or not connection_id:
            raise RuntimeError("The account or target mode is missing for the margin mode change.")

        with self.database.connect() as connection:
            managed = connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM grid_runs
                    WHERE user_id = %s AND exchange_connection_id = %s
                      AND status IN ('STARTING', 'RUNNING', 'STOPPING')
                ) OR EXISTS (
                    SELECT 1 FROM calculator_orders
                    WHERE user_id = %s AND exchange_connection_id = %s
                      AND status IN (
                        'SUBMITTING', 'ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL', 'NEEDS_ATTENTION'
                      )
                ) AS active
                """,
                (user_id, connection_id, user_id, connection_id),
            ).fetchone()
        if managed and managed["active"]:
            raise RuntimeError(
                "Margin mode change blocked: an active trading session is using the account."
            )

        with self._client(user_id, connection_id=connection_id) as client:
            current = str(client.account_info().get("marginMode") or "")
            if current != desired:
                blocker = _margin_mode_change_blocker(
                    list(client.positions().get("list") or []),
                    list(client.open_orders().get("list") or []),
                )
                if blocker:
                    raise RuntimeError(blocker)
                result = client.set_margin_mode(desired)
                reasons = result.get("reasons") or []
                if reasons:
                    message = next(
                        (str(row.get("reasonMsg")) for row in reasons if row.get("reasonMsg")),
                        "Bybit did not allow changing the margin mode.",
                    )
                    raise RuntimeError(message)
                current = str(client.account_info().get("marginMode") or "")
            if current != desired:
                raise RuntimeError("Bybit has not confirmed the selected margin mode.")

        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE exchange_connections
                SET margin_mode = %s, verified_at = now(), updated_at = now()
                WHERE id = %s AND user_id = %s
                """,
                (desired, connection_id, user_id),
            )

    def _add_margin(self, command: dict[str, Any]) -> None:
        if command.get('margin_transfer_state') == 'ACCEPTED':
            return  # HTTP already succeeded before a worker restart; never replay it.
        if command.get('margin_transfer_state') in {'SUBMITTING','UNCERTAIN'}:
            raise RuntimeError('Margin top-up not confirmed; resubmission blocked.')
        if command.get('margin_request_id'):
            # (Demo identity only). An explicit exchange rejection is terminal for this UUID: a
            # reclaimed/crashed original with durable REJECTED is never sent again (legacy/Live unchanged).
            from .grid_margin_requests import REJECTED_WORKER_TEXT, validate_margin_command
            if command.get('margin_transfer_state') == 'REJECTED':
                raise RuntimeError(REJECTED_WORKER_TEXT)
            # Under the run lock and BEFORE any native client: the DURABLE transfer state is re-read (no
            # replay), the original must still be its exact bound account/run/coin/amount in the bound cycle
            # generation of a non-terminal run/coin (preserved legacy margin availability), and the PASSED
            # snapshot must equal it. A refusal leaves margin_transfer_state untouched (= NOT_SENT).
            saved = validate_margin_command(self.database, command)
            if saved is None:
                return  # durable ACCEPTED: the HTTP already succeeded; never replay it.
            # The native call uses ONLY the verified durable original (equal to the snapshot by validation).
            command = {**command, 'user_id': saved['user_id'], 'run_id': saved['run_id'],
                       'symbol': saved['symbol'], 'amount_usdt': saved['amount_usdt'],
                       'exchange_connection_id': saved['exchange_connection_id']}
        scope = self._manual_margin_scope(command)
        with (self._client(str(command["user_id"]), connection_id=scope["account_id"]) if scope else self._client(
            str(command["user_id"]), run_id=str(command["run_id"]),
        )) as client:
            margin_mode = (client.symbol_margin_mode(command["symbol"]) if getattr(client, "exchange", "BYBIT") == "BINANCE" else account_margin_mode(client.account_info()))
            if margin_mode != "ISOLATED_MARGIN":
                raise RuntimeError(
                    "Adding margin is blocked: the latest confirmed Bybit account mode is not Isolated."
                )
            def transfer_state(value):
                with self.database.connect() as db:
                    db.execute('UPDATE grid_commands SET margin_transfer_state=%s WHERE id=%s',
                               (value,command['id']))
            amount_text = _bybit_margin_text(command['amount_usdt'])
            if scope:
                # Demo only: a queued command cannot spend cash reserved since its quote.
                # Fresh native wallet + fresh shared reservations; a block leaves the transfer state untouched.
                bound = getattr(client, '_coinhelm_portfolio_account_id', scope['account_id'])
                if str(bound) != scope['account_id']:
                    raise RuntimeError('Margin top-up blocked: the exchange client does not match the Grid session\'s account.')
                from .grid_neutral_portfolio import manual_margin_funds, require_manual_margin_amount
                from .multi_grid import _native_free_usdt
                funds = manual_margin_funds(self.database, scope['account_id'], scope['run_id'], command['symbol'],
                                            _native_free_usdt(client.wallet_balance(), margin_mode), client=client)
                require_manual_margin_amount(funds, Decimal(amount_text))
            transfer_state('SUBMITTING')
            try:
                client.add_margin(command["symbol"], amount_text)
            except Exception as exc:
                transfer_state('REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN')
                raise
            transfer_state('ACCEPTED')

    def _manual_margin_scope(self, command: dict[str, Any]) -> dict[str, str] | None:
        """exact Demo run/account/user of an ADD_MARGIN command; None keeps the Live path."""
        user_id, run_id = str(command.get("user_id") or ""), str(command.get("run_id") or "")
        row = None
        if run_id:
            with self.database.connect() as connection:
                row = connection.execute(
                    """SELECT r.id, r.user_id, r.trading_mode AS run_mode, r.exchange_connection_id,
                              a.user_id AS account_user_id, a.trading_mode AS account_mode
                       FROM grid_runs r LEFT JOIN exchange_connections a ON a.id = r.exchange_connection_id
                       WHERE r.id = %s""",
                    (run_id,),
                ).fetchone()
        if not row:
            raise RuntimeError("Margin top-up blocked: the command's Grid session was not found.")
        if "DEMO" not in {str(row.get("run_mode")), str(row.get("account_mode"))}:
            return None
        if (
            row.get("run_mode") != "DEMO" or row.get("account_mode") != "DEMO"
            or not row.get("exchange_connection_id") or not command.get("symbol")
            or str(row.get("user_id")) != user_id or str(row.get("account_user_id")) != user_id
        ):
            raise RuntimeError("Margin top-up blocked: the command's Demo account, session or user is not confirmed.")
        return {"run_id": str(row["id"]), "account_id": str(row["exchange_connection_id"])}

    def _update_position_protection(self, command: dict[str, Any]) -> None:
        take_profit = command.get("take_profit_price")
        stop_loss = command.get("stop_loss_price")
        if take_profit is None and stop_loss is None:
            raise RuntimeError("The command does not contain TP or SL changes.")
        with self.database.connect() as connection:
            retained=connection.execute("SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s",
                (command['run_id'],command['symbol'])).fetchone()
        if retained and retained.get('status')=='POSITION_ONLY' and (retained.get('retained_native_tp_enabled') or take_profit is not None):
            with self.database.connect() as connection:
                connection.execute('UPDATE grid_run_symbols SET retained_native_tp_enabled=true WHERE run_id=%s AND symbol=%s',(command['run_id'],command['symbol']))
                retained['retained_native_tp_enabled']=True
                if take_profit is not None:
                    connection.execute('UPDATE grid_run_symbols SET take_profit_price=%s WHERE run_id=%s AND symbol=%s',
                        (take_profit,command['run_id'],command['symbol']))
                    retained['take_profit_price']=take_profit
                if stop_loss is not None:
                    config=connection.execute("SELECT c.session_profit_protection_enabled FROM grid_runs r JOIN grid_account_configs c ON c.user_id=r.user_id AND c.exchange_connection_id=r.exchange_connection_id WHERE r.id=%s",(command['run_id'],)).fetchone()
                    if Decimal(str(stop_loss))==ZERO and config and config['session_profit_protection_enabled']:
                        raise RuntimeError('First, disable profit protection for the entire Grid session: it requires Stop Loss.')
                    connection.execute('UPDATE grid_run_symbols SET stop_loss_price=%s,planned_stop_loss_risk_usdt=CASE WHEN %s::numeric IS NULL THEN NULL ELSE planned_stop_loss_risk_usdt END WHERE run_id=%s AND symbol=%s',
                        (stop_loss or None,stop_loss or None,command['run_id'],command['symbol']))
                    retained['stop_loss_price']=stop_loss or None
            if stop_loss is not None:
                self._update_risk_after_protection(str(command['run_id']),command['symbol'],Decimal(str(stop_loss))) if stop_loss else None
            with self._client(str(command['user_id']),run_id=str(command['run_id'])) as client:
                position=next((p for p in client.position(command['symbol'])['list'] if p['symbol']==command['symbol'] and _size(p)>ZERO),None)
                if position is None:raise RuntimeError('The exchange has not confirmed the retained position.')
                if take_profit is not None:
                    from .grid_retained_adapter import authorize_replacement
                    authorize_replacement(self,client,retained,position,command)
                self._ensure_final_take_profit(client,retained,position)
                if command.get('id') is not None and str(((retained.get('native_tp_state') or {}).get('replacementAuthorization') or {}).get('commandId'))==str(command['id']):
                    # Confirm through native history/open orders, never the send acknowledgement.
                    with self.database.connect() as connection:
                        retained=connection.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                            (command['run_id'],command['symbol'])).fetchone()
                    self._ensure_final_take_profit(client,retained,position)
                # A saved target or a native acknowledgement is not proof of
                # protection. The supervisor may still be waiting for cells,
                # cancellation history, or the exact newly submitted order.
                with self.database.connect() as connection:
                    state=connection.execute('SELECT native_tp_state FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                        (command['run_id'],command['symbol'])).fetchone()['native_tp_state'] or {}
                expected='OPEN' if Decimal(str(retained.get('take_profit_price') or 0))>ZERO else 'OFF'
                if state.get('status')!=expected:
                    if state.get('status') in {'VERIFYING','CANCELLING','WAITING_POSITION'}:
                        return False  # Keep the command PROCESSING through native reconciliation.
                    raise RuntimeError('The TP change is saved, but the exchange order is not confirmed. '
                        + ('We are waiting for the exact history of the removal of old cells. ' if state.get('status')=='WAITING_CELLS' else 'TP reconciliation is not yet completed. ')
                        + 'The availability of protection at the saved price has not been confirmed.')
            return
        if take_profit is None and stop_loss is None:
            raise RuntimeError("The command does not contain TP or SL changes.")
        if stop_loss is not None and Decimal(str(stop_loss)) == ZERO:
            with self.database.connect() as connection:
                config = connection.execute(
                    """
                    SELECT c.session_profit_protection_enabled
                    FROM grid_runs r
                    JOIN grid_account_configs c ON c.user_id = r.user_id AND c.exchange_connection_id = r.exchange_connection_id
                    WHERE r.id = %s
                    """,
                    (command["run_id"],),
                ).fetchone()
            if config and config["session_profit_protection_enabled"]:
                raise RuntimeError(
                    "First, disable profit protection for the entire Grid session: it requires Stop Loss."
                )
        requested: dict[str, str | None] = {}
        if take_profit is not None:
            requested["take_profit"] = _text(take_profit)
        if stop_loss is not None:
            requested["stop_loss"] = None if Decimal(str(stop_loss)) == ZERO else _text(stop_loss)
        with self._client(
            str(command["user_id"]), run_id=str(command["run_id"]),
        ) as client:
            client.set_trading_stop(command["symbol"], **requested)
            rows = client.position(command["symbol"]).get("list") or []
        position = next(
            (
                row for row in rows
                if row.get("symbol") == command["symbol"]
                and Decimal(str(row.get("size") or ZERO)) > ZERO
            ),
            None,
        )
        if not position:
            raise RuntimeError("Bybit did not confirm the open position after the TP/SL change.")
        checks = (
            ("takeProfit", take_profit, "Take Profit"),
            ("stopLoss", stop_loss, "Stop Loss"),
        )
        for field, expected, label in checks:
            if expected is None:
                continue
            actual_number = Decimal(str(position.get(field) or ZERO))
            expected_number = Decimal(str(expected))
            if actual_number != expected_number:
                raise RuntimeError(f"Bybit did not confirm the requested {label}.")
        if take_profit is not None:
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_run_symbols
                    SET take_profit_price = %s, updated_at = now()
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (take_profit, command["run_id"], command["symbol"]),
                )
        if stop_loss is not None:
            stop_number = Decimal(str(stop_loss))
            if stop_number == ZERO:
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE grid_run_symbols
                        SET stop_loss_price = NULL,
                            planned_stop_loss_risk_usdt = NULL,
                            updated_at = now()
                        WHERE run_id = %s AND symbol = %s
                        """,
                        (command["run_id"], command["symbol"]),
                    )
            else:
                self._update_risk_after_protection(
                    str(command["run_id"]), command["symbol"], stop_number,
                )

    def _cancel_dashboard_order(self, command: dict[str, Any]) -> None:
        symbol = str(command.get("symbol") or "")
        order_id = str(command.get("exchange_order_id") or "")
        connection_id = str(command.get("exchange_connection_id") or "")
        calculator_order_id = str(command.get("calculator_order_id") or "")
        user_id = str(command["user_id"])
        if not symbol or not order_id or not connection_id:
            raise RuntimeError("Cannot cancel the order: account, instrument or order ID is missing.")
        if calculator_order_id:
            with self.database.connect() as connection:
                linked = connection.execute(
                    """
                    UPDATE calculator_orders
                    SET entry_cancel_requested_at = COALESCE(entry_cancel_requested_at, now()),
                        updated_at = now()
                    WHERE id = %s AND user_id = %s AND exchange_connection_id = %s
                      AND symbol = %s AND exchange_order_id = %s
                    RETURNING id
                    """,
                    (calculator_order_id, user_id, connection_id, symbol, order_id),
                ).fetchone()
            if not linked:
                raise RuntimeError("The Calculator order does not belong to the specified account or instrument.")
        with self._client(
            user_id, connection_id=connection_id,
        ) as client:
            open_rows = client.open_orders_for_symbol(symbol).get("list") or []
            exact = next(
                (row for row in open_rows if str(row.get("orderId") or "") == order_id),
                None,
            )
            if exact is None:
                return
            client.cancel_order(symbol, order_id=order_id)

    def _close_calculator_position(self, command: dict[str, Any]) -> None:
        calculator_order_id = str(command.get("calculator_order_id") or "")
        user_id = str(command["user_id"])
        connection_id = str(command.get("exchange_connection_id") or "")
        if not calculator_order_id or not connection_id:
            raise RuntimeError("Cannot close the Calculator position: the order or account is missing.")
        with self.database.connect() as connection:
            order = connection.execute(
                """
                SELECT * FROM calculator_orders
                WHERE id = %s AND user_id = %s AND exchange_connection_id = %s
                """,
                (calculator_order_id, user_id, connection_id),
            ).fetchone()
        if not order:
            raise RuntimeError("Calculator position not found.")
        if order["status"] == "COMPLETED_MANUAL":
            return
        if order["status"] != "CLOSING_MANUAL":
            raise RuntimeError("The Calculator position is not ready for manual closing.")
        symbol = str(order["symbol"])
        with self._client(user_id, connection_id=connection_id) as client:
            existing = self._history_match(client, order, "manual_close_order_link_id") or {}
            if existing.get("orderId"):
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE calculator_orders
                        SET manual_close_exchange_order_id = %s,
                            final_close_order_id = %s, updated_at = now()
                        WHERE id = %s
                        """,
                        (existing["orderId"], existing["orderId"], calculator_order_id),
                    )
                return
            for order_id in (
                order.get("exchange_order_id"), order.get("take_profit_exchange_order_id"),
            ):
                if not order_id:
                    continue
                try:
                    client.cancel_order(symbol, order_id=str(order_id))
                except BybitError:
                    pass
            positions = client.position(symbol).get("list") or []
            position = next(
                (row for row in positions if row.get("symbol") == symbol and _size(row) > ZERO),
                None,
            )
            if position is None:
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE calculator_orders
                        SET status = 'COMPLETED_MANUAL', completed_at = now(),
                            error_text = NULL, updated_at = now()
                        WHERE id = %s
                        """,
                        (calculator_order_id,),
                    )
                return
            expected_side = "Buy" if order["direction"] == "LONG" else "Sell"
            if position.get("side") and position.get("side") != expected_side:
                raise RuntimeError("The position side does not match the Calculator order.")
            quantity = _size(position)
            close_side = "Sell" if order["direction"] == "LONG" else "Buy"
            result = client.place_order(
                symbol=symbol, side=close_side, order_type="Market",
                quantity=_text(quantity), order_link_id=str(order["manual_close_order_link_id"]),
                reduce_only=True,
            )
            exchange_order_id = str(result.get("orderId") or "")
            if not exchange_order_id:
                raise RuntimeError("Bybit did not return order ID for manual closing.")
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE calculator_orders
                    SET manual_close_exchange_order_id = %s,
                        final_close_order_id = %s, error_text = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (exchange_order_id, exchange_order_id, calculator_order_id),
                )

    def _start_run(self, run_id: str, user_id: str) -> None:
        with self.database.connect() as connection:
            run = connection.execute(
                "SELECT trading_mode, status, stop_requested FROM grid_runs WHERE id = %s", (run_id,),
            ).fetchone()
        if run and str(run.get("trading_mode")) == "DEMO":
            self._start_demo_run(run_id, user_id, run)
            return
        # Live/legacy START is intentionally unchanged.
        with self.database.connect() as connection:
            symbols = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s ORDER BY symbol", (run_id,),
            ).fetchall()
        with self._client(user_id, run_id=run_id) as client:
            for symbol in symbols:
                try:
                    self._enter_symbol(client, symbol)
                except Exception as exc:
                    self._symbol_error(run_id, symbol["symbol"], str(exc))
        with self.database.connect() as connection:
            counts = connection.execute(
                """
                SELECT count(*) FILTER (WHERE status <> 'ERROR') AS healthy
                FROM grid_run_symbols WHERE run_id = %s
                """,
                (run_id,),
            ).fetchone()
            status = "RUNNING" if int(counts["healthy"] or 0) else "ERROR"
            connection.execute(
                "UPDATE grid_runs SET status = %s, updated_at = now() WHERE id = %s",
                (status, run_id),
            )

    def _demo_entry_admission(
        self, run_id: str, symbol_name: str, *, run_statuses: tuple[str, ...],
    ) -> tuple[str, dict[str, Any] | None]:
        """one Demo admission for START, START_SYMBOL and the monitor.

        Reads the run and symbol fresh (callers hold the run advisory lock) and returns:
        - "ENTER": Demo run in `run_statuses`, no stop request, symbol STARTING and no
          ENTRY journaled for its current cycle. Only then may `_enter_symbol` run; its
          foreign position/order guard stays the authority on native state.
        - "OWNED_ENTRY": the symbol is STARTING but an ENTRY of the same cycle is
          already journaled (interrupted between the journal write and ENTERING). The
          symbol is moved STARTING -> ENTERING under exact run/symbol/cycle/generation
          guards, so the existing ENTERING reconciliation resolves that saved identity
          from native facts. No new ID, no native write, nothing marked FILLED here.
        - "SKIP": anything else (already ENTERING/RUNNING/terminal, stop requested, run
          not admissible, non-Demo). No write, no ERROR.
          also SKIP (with a visible, non-terminal wait text and no native call)
          when a NEW entry would open a coin of this Demo account whose earlier TP/SL change
          has an unconfirmed native outcome, on any run of the account (shared guard). The
          check runs at entry time, so a run created before the uncertainty marker cannot open
          after it. An OWNED_ENTRY (already journaled) is reconciliation, not new exposure.
        """
        with self.database.connect() as connection:
            run = connection.execute(
                "SELECT trading_mode, status, stop_requested FROM grid_runs WHERE id = %s", (run_id,),
            ).fetchone()
            row = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                (run_id, symbol_name),
            ).fetchone()
        if (not run or not row or str(run.get("trading_mode")) != "DEMO"
                or run.get("stop_requested") or str(run.get("status")) not in run_statuses
                or row.get("status") != "STARTING"):
            return "SKIP", row
        if self._latest_order(row, "ENTRY") is None:
            if self._native_protection_entry_hold(run_id, row):
                return "SKIP", row
            return "ENTER", row
        with self.database.connect() as connection:
            moved = connection.execute(
                """
                UPDATE grid_run_symbols SET status = 'ENTERING', updated_at = now()
                WHERE run_id = %s AND symbol = %s AND status = 'STARTING'
                  AND cycle_number = %s AND cycle_generation IS NOT DISTINCT FROM %s
                RETURNING symbol
                """,
                (run_id, symbol_name, row["cycle_number"], row.get("cycle_generation")),
            ).fetchone()
        if not moved:
            return "SKIP", row
        return "OWNED_ENTRY", {**row, "status": "ENTERING"}

    def _native_protection_entry_hold(self, run_id: str, row: dict[str, Any]) -> bool:
        """Demo only; called from _demo_entry_admission: shared user+account+symbol
        native-uncertainty guard before any native read/write of a new entry. Holds with the existing
        visible wait (symbol stays STARTING; stop/close stay available); never ERROR, never a replay."""
        from .grid_protection_admission import entry_hold_text, run_symbol_uncertainty
        with self.database.connect() as connection:
            held = run_symbol_uncertainty(connection, run_id, row["symbol"])
        if not held:
            return False
        if self._stop_before_new_entry_if_requested(run_id, row["symbol"]):
            return True  # an existing stop-before-entry policy still finishes the prepared cycle (no exposure)
        self._symbol_wait(row, entry_hold_text(row["symbol"]))
        return True

    def _start_demo_run(self, run_id: str, user_id: str, run: dict[str, Any]) -> None:
        """Demo only: a queued START is state-aware.

        The monitor may legitimately enter a STARTING symbol before this run's START
        command is claimed (both hold the same run advisory lock, so they are
        serialized). START therefore enters only through `_demo_entry_admission`.
        A START for a run that is no longer STARTING, or whose stop was requested,
        changes nothing: no client, no symbol write, no run promotion.
        START DONE means the command was processed; it is not native proof.
        """
        if run.get("stop_requested") or str(run.get("status")) != "STARTING":
            return
        with self.database.connect() as connection:
            symbols = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s ORDER BY symbol", (run_id,),
            ).fetchall()
        admitted = []
        for listed in symbols:
            if listed["status"] != "STARTING":
                continue
            admission, _row = self._demo_entry_admission(
                run_id, listed["symbol"], run_statuses=DEMO_START_RUN_STATUSES,
            )
            if admission == "ENTER":
                admitted.append(listed["symbol"])
        if admitted:
            with self._client(user_id, run_id=run_id) as client:
                for name in admitted:
                    # Re-check right before the native write; never enter from a stale snapshot.
                    admission, symbol = self._demo_entry_admission(
                        run_id, name, run_statuses=DEMO_START_RUN_STATUSES,
                    )
                    if admission != "ENTER":
                        continue
                    try:
                        self._enter_symbol(client, symbol)
                    except Exception as exc:
                        self._symbol_error(run_id, name, str(exc))
        with self.database.connect() as connection:
            counts = connection.execute(
                """
                SELECT count(*) AS total,
                       count(*) FILTER (WHERE status NOT IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')) AS active,
                       count(*) FILTER (WHERE status = 'ERROR') AS errors
                FROM grid_run_symbols WHERE run_id = %s
                """,
                (run_id,),
            ).fetchone()
            total, active, errors = (int(counts[key] or 0) for key in ("total", "active", "errors"))
            # RUNNING hands the lifecycle to the monitor; it is not activation proof.
            # All-terminal without all-ERROR stays STARTING for _finish_run_if_terminal.
            status = "RUNNING" if active else ("ERROR" if total and errors == total else None)
            if status:
                connection.execute(
                    """
                    UPDATE grid_runs SET status = %s, updated_at = now()
                    WHERE id = %s AND status = 'STARTING' AND NOT COALESCE(stop_requested, false)
                    """,
                    (status, run_id),
                )

    def _start_demo_symbol(self, run_id: str, user_id: str, symbol_name: str) -> None:
        """Demo only: START_SYMBOL shares START's admission. Errors propagate
        to the command exactly as on the legacy path."""
        admission, _row = self._demo_entry_admission(
            run_id, symbol_name, run_statuses=DEMO_ENTRY_RUN_STATUSES,
        )
        if admission != "ENTER":
            return
        with self._client(user_id, run_id=run_id) as client:
            admission, symbol = self._demo_entry_admission(
                run_id, symbol_name, run_statuses=DEMO_ENTRY_RUN_STATUSES,
            )
            if admission == "ENTER":
                self._enter_symbol(client, symbol)

    def _enter_symbol(self, client: BybitClient, symbol_row: dict[str, Any]) -> None:
        if self._stop_before_new_entry_if_requested(
            symbol_row["run_id"], symbol_row["symbol"],
        ):
            return
        symbol = symbol_row["symbol"]
        positions = client.position(symbol).get("list") or []
        position = next((row for row in positions if row.get("symbol") == symbol), None)
        open_orders = client.open_orders_for_symbol(symbol).get("list") or []
        if _size(position) > ZERO or open_orders:
            raise RuntimeError("The launch is blocked: Bybit already has a position or orders for the instrument.")
        from .grid_neutral_portfolio import reserved
        portfolio_account = getattr(client, '_coinhelm_portfolio_account_id', None)
        if portfolio_account and reserved(self.database, portfolio_account,client=client) > ZERO:
            from .multi_grid import _free_usdt
            available = _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN')
            if available is None or available < Decimal(str(symbol_row['investment_usdt'])):
                raise ValueError('There are not enough free USDT after neutral grid reserves. entry not sent.')
        self._assert_new_live_exposure_enabled(symbol_row["run_id"])
        from .grid_position_build import gradual,start_long_flat
        if gradual(symbol_row) and Decimal(str(symbol_row['initial_market_quantity']))==ZERO:
            start_long_flat(self,client,symbol_row)
            return
        from .trading_budget import balanced_long
        if balanced_long(symbol_row):
            if getattr(client,'exchange','')=='BYBIT':
                from .exchange.bybit import account_margin_mode
                if account_margin_mode(client.account_info())!='ISOLATED_MARGIN':
                    raise GridActivationBlocked('New LONG with a shared budget requires Isolated on Bybit.')
            # Shared exact One-way snapshot (same adapter method as SHORT/Neutral):
            # Binance V3 omits flat symbols, V2 proves an explicit zero BOTH row.
            exact_reader = getattr(client, 'neutral_position', None)
            try:
                exact = (exact_reader(symbol).get('list') or []) if exact_reader else positions
            except Exception as exc:
                raise GridActivationBlocked('The exchange has not confirmed that the One-way LONG position is available for entry.') from exc
            exact_row = next((row for row in exact if row.get('symbol') == symbol), None)
            if (len(exact)!=1 or exact_row is None or str(exact_row.get('positionIdx'))!='0'
                    or _size(exact_row) > ZERO):
                raise GridActivationBlocked('The exchange has not confirmed that the One-way LONG position is available for entry.')
            from .grid_long_budget import check_entry
            from .multi_grid import _free_usdt
            available = _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN')
            if available is None or available < Decimal(str(symbol_row['investment_usdt'])):
                raise GridActivationBlocked('Free USDT after reserves do not cover the budget of the new LONG.')
            if (symbol_row.get('reserve_first') or {}).get('policy')!='RESERVE_THEN_EQUAL_SIDES_V1':
                raise GridActivationBlocked('Recalculate LONG: first the liquidation reserve, then 50/50.')
            instrument = client.instrument_info(symbol)['list'][0]
            book = client.orderbook(symbol, limit=1)
            reference = symbol_row.get('entry_price') or book['a'][0][0]
            rebased = rebase_symbol_plan(symbol_row,average_entry=reference,tick_size=instrument['priceFilter']['tickSize'])
            try:
                check_entry(symbol_row,reference,rebased['prices'])
                from .grid_reserve_first import validate_fixed
                fresh_reserve = validate_fixed(client,dict(symbol=symbol,geometryParameters=symbol_row.get('geometry_parameters'),fullInitialMarketQty=(symbol_row.get('geometry_parameters') or {}).get('fullInitialMarketQty'),investmentUsdt=str(symbol_row['investment_usdt']),centerPrice=str(reference),
                    initialMarketQty=str(symbol_row['initial_market_quantity']),qtyPerCell=str(symbol_row['quantity_per_cell']),
                    reserveFirst=symbol_row['reserve_first'],buyCells=buy_count(symbol_row),prices=rebased['prices'],
                    leverage=str(symbol_row['leverage']),makerFeeRate=str(symbol_row['maker_fee_rate']),takerFeeRate=str(symbol_row['taker_fee_rate'])),instrument)
                if fresh_reserve != symbol_row.get('reserve_first'):
                    # Fresh reserve at entry replaces the quoted one.
                    from psycopg.types.json import Jsonb
                    with self.database.connect() as db:
                        db.execute('UPDATE grid_run_symbols SET reserve_first=%s WHERE run_id=%s AND symbol=%s',
                                   (Jsonb(fresh_reserve), symbol_row['run_id'], symbol))
                    symbol_row = {**symbol_row, 'reserve_first': fresh_reserve}
                from .grid_budget_geometry import startup_projection
                startup_projection(client,dict(symbol=symbol,geometryParameters=symbol_row.get('geometry_parameters'),fullInitialMarketQty=(symbol_row.get('geometry_parameters') or {}).get('fullInitialMarketQty'),centerPrice=str(reference),initialMarketQty=str(symbol_row['initial_market_quantity']),qtyPerCell=str(symbol_row['quantity_per_cell']),reserveFirst=symbol_row.get('reserve_first'),buyCells=buy_count(symbol_row),prices=rebased['prices'],leverage=str(symbol_row['leverage']),makerFeeRate=str(symbol_row['maker_fee_rate']),takerFeeRate=str(symbol_row['taker_fee_rate'])),instrument)
            except ValueError as exc:
                raise GridActivationBlocked(str(exc)) from exc
        if (symbol_row.get('geometry_parameters') or {}).get('checkLongEntryLadder'):
            from .grid_flexible_cash import margin_mode
            from .grid_long_entry_risk import check_ladder
            from .grid_reserve_first import startup_total
            if client.exchange == 'BYBIT' and (
                margin_mode(client, symbol) != 'ISOLATED_MARGIN' or len(positions) != 1
                or position is None or str(position.get('positionIdx')) != '0'
                or position.get('size') in (None, '') or Decimal(str(position['size'])) != ZERO
            ):
                raise GridActivationBlocked('The exchange has not confirmed an available Isolated One-way pair for LONG.')
            instrument = next((row for row in client.instrument_info(symbol)['list'] if row.get('symbol') == symbol), None)
            ticker = next((row for row in _entry_tickers(client, symbol)['list'] if row.get('symbol') == symbol), {})
            if instrument is None:
                raise GridActivationBlocked('The exchange has not confirmed the LONG entry instrument.')
            entry_reference = symbol_row.get('entry_price') or ticker.get('ask1Price')
            rebased = rebase_symbol_plan(symbol_row, average_entry=entry_reference,
                                        tick_size=instrument['priceFilter']['tickSize'])
            result = check_ladder(client, symbol, instrument, entry=entry_reference,
                initial_quantity=symbol_row['initial_market_quantity'],
                buy_prices=list(reversed(rebased['prices'][:buy_count(symbol_row)])),
                cell_quantity=symbol_row['quantity_per_cell'], taker=symbol_row['taker_fee_rate'],
                leverage=symbol_row['leverage'],
                startup_reserve=startup_total(symbol_row.get('reserve_first')))
            if not result['passes']:
                raise GridActivationBlocked(result['message'])
        if getattr(client, "exchange", "BYBIT") == "BINANCE":
            client.prepare_grid_symbol(
                symbol, _text(symbol_row["leverage"]),
                notional=_text(Decimal(str(symbol_row["investment_usdt"])) * Decimal(str(symbol_row["leverage"]))),
            )
        else:
            client.set_leverage(symbol, _text(symbol_row["leverage"]))
        link_id = self._link(symbol_row["run_id"], symbol, symbol_row["cycle_number"], "E", None)
        entry_price = symbol_row.get("entry_price")
        entry_type = "Limit" if entry_price is not None else "Market"
        if entry_price is not None:
            tickers = _entry_tickers(client, symbol).get("list") or []
            fresh = next((row for row in tickers if row.get("symbol") == symbol), {})
            ask = Decimal(str(fresh.get("ask1Price") or "0"))
            if not ask.is_finite() or ask <= ZERO or Decimal(str(entry_price)) >= ask:
                raise BybitError("The price of the pending BUY has already been reached or the new price is unknown. Recalculate the entry.", rejected=True)
            if not callable(getattr(client, "place_grid_entry", None)):
                raise BybitError("The adapter does not confirm support for a pending entry with protection.", rejected=True)
        # Persist identity before both protection and exposure writes. An
        # uncertain response must never create a second Market entry.
        local_id = self._record_order(
            symbol_row, role="ENTRY", side="Buy", order_type=entry_type,
            quantity=symbol_row["initial_market_quantity"], price=entry_price,
            level_index=None, link_id=link_id, exchange_order_id=None,
            reduce_only=False, post_only=entry_price is not None, status="SUBMITTING",
        )
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_run_symbols SET status = 'ENTERING', started_at = now(), updated_at = now() WHERE run_id = %s AND symbol = %s",
                (symbol_row["run_id"], symbol),
            )
        try:
            submit = client.place_grid_entry if entry_price is not None else client.place_order
            result = submit(
                symbol=symbol, side="Buy", order_type=entry_type,
                quantity=_text(symbol_row["initial_market_quantity"]), order_link_id=link_id,
                **({"price": _text(entry_price), "time_in_force": "PostOnly"} if entry_price is not None else {}),
                take_profit=_text(symbol_row["take_profit_price"]),
                stop_loss=_text(symbol_row["stop_loss_price"]) if symbol_row["stop_loss_price"] is not None else None,
            )
        except BybitError as exc:
            if exc.rejected:
                if getattr(client, "exchange", "BYBIT") == "BINANCE":
                    client.clear_flat_protection(symbol)
                self._mark_order(local_id, "REJECTED")
                raise
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE grid_run_symbols SET error_text = %s, updated_at = now() WHERE run_id = %s AND symbol = %s",
                    ("The exchange has not confirmed submission. Checking the saved ID without submitting another entry.", symbol_row["run_id"], symbol),
                )
            return
        if not result.get("orderId"):
            return
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_orders SET exchange_order_id = %s, status = 'SUBMITTED', updated_at = now() WHERE id = %s",
                (str(result["orderId"]), local_id),
            )
        return

    def _delayed_entry_status(self, client, run, symbol, entry, position):
        def native_number(value):
            try:
                number = Decimal(str(value))
                if not number.is_finite():
                    raise ValueError("nonfinite")
                return number
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise BybitError("Delayed entry: the exchange did not confirm the numerical parameters of the order.") from exc

        rows = client.order_history(symbol["symbol"], entry["order_link_id"]).get("list") or []
        matches = [row for row in rows if row.get("orderLinkId") == entry["order_link_id"]]
        if not matches:
            # Bybit history can omit a still-open resting order.
            rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
            matches = [row for row in rows if row.get("orderLinkId") == entry["order_link_id"]]
        if len(matches) != 1:
            raise BybitError("Delayed entry: waiting for unambiguous confirmation of the saved ID; no retry is submitted.")
        native = matches[0]
        if not native.get("orderId") or (entry.get("exchange_order_id") and
                str(native["orderId"]) != str(entry["exchange_order_id"])):
            raise BybitError("Delayed entry: native ID does not match log.")
        if (native.get("symbol") != symbol["symbol"] or native.get("side") != "Buy"
                or native.get("orderType") != "Limit" or native.get("reduceOnly") is not False
                or native.get("timeInForce") != "PostOnly"
                or native_number(native.get("qty")) != Decimal(str(entry["quantity"]))
                or native_number(native.get("price")) != Decimal(str(symbol["entry_price"]))):
            raise BybitError("Delayed entry: the parameters of the native order do not match the saved plan.")
        if native.get("cumExecQty") in (None, ""):
            raise BybitError("Delayed entry: executed volume is unknown.")
        filled = native_number(native["cumExecQty"])
        status = str(native.get("orderStatus") or "")
        if not filled.is_finite() or filled < ZERO or filled > Decimal(str(entry["quantity"])):
            raise BybitError("Delayed entry: incorrect executed volume.")
        # Bind a previously uncertain response without submitting another order.
        with self.database.connect() as connection:
            connection.execute("""UPDATE grid_orders SET exchange_order_id=%s,
                executed_quantity=%s, updated_at=now() WHERE id=%s""",
                (str(native["orderId"]), filled, entry["id"]))
        entry["exchange_order_id"] = str(native["orderId"])
        terminal = status in {"Filled", "Cancelled", "Rejected", "Deactivated", "PartiallyFilledCanceled"}
        if filled > ZERO and _size(position) != filled and not terminal:
            client.cancel_order(symbol["symbol"], order_id=str(native["orderId"]))
            raise BybitError("The partially filled entry quantity changed; the unfilled remainder is being canceled before position reconciliation.")
        if _size(position) > ZERO:
            self._ensure_position_protection(client, symbol, position)
        live_disabled = run.get("trading_mode") == "LIVE" and not run.get("live_trading_enabled", False)
        if live_disabled and not terminal:
            client.cancel_order(symbol["symbol"], order_id=str(native["orderId"]))
            return ""
        if status == "Filled":
            if filled != Decimal(str(entry["quantity"])):
                raise BybitError("Delayed entry: Filled without confirmation of full volume.")
            return status
        if terminal:
            self._mark_order(entry["id"], "CANCELLED" if status != "Rejected" else "REJECTED")
            # Partial inventory is protected and retained, never rounded up or re-bought.
            if filled > ZERO and _size(position) == ZERO:
                raise BybitError("Partial entry completed; We are awaiting reconciliation of the position/protective closure.")
            next_status = "POSITION_ONLY" if _size(position) > ZERO else "STOPPED"
            with self.database.connect() as connection:
                connection.execute("""UPDATE grid_run_symbols SET status=%s,
                    close_method='DELAYED_ENTRY_CANCELLED', error_text=%s,
                    stopped_at=CASE WHEN %s='STOPPED' THEN now() ELSE stopped_at END, updated_at=now()
                    WHERE run_id=%s AND symbol=%s""",
                    (next_status, "Pending entry canceled. No new buy is submitted; the filled quantity remains protected by TP/SL."
                     if filled > ZERO else "The pending entry did not fill or was rejected by PostOnly. No Market replacement is submitted.",
                     next_status, symbol["run_id"], symbol["symbol"]))
            if next_status == "STOPPED" and getattr(client, "exchange", "BYBIT") == "BINANCE":
                client.clear_flat_protection(symbol["symbol"])
        return ""

    def _record_order(
        self, symbol_row: dict[str, Any], *, role: str, side: str, order_type: str,
        quantity: Any, price: Any, level_index: int | None, link_id: str,
        exchange_order_id: str | None, reduce_only: bool, post_only: bool,
        status: str, paired_order_id: str | None = None,
        source_fill_quantity: Any = None, cell_min_net_usdt: Any = None,
        time_in_force: str | None = None,
    ) -> str:
        order_id = str(uuid.uuid4())
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO grid_orders (
                    id, run_id, symbol, cycle_number, level_index,
                    exchange_order_id, order_link_id, role, side, order_type,
                    price, quantity, status, reduce_only, post_only, paired_order_id,
                    source_fill_quantity, cell_min_net_usdt
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    order_id, symbol_row["run_id"], symbol_row["symbol"], symbol_row["cycle_number"],
                    level_index, exchange_order_id, link_id, role, side, order_type,
                    price, quantity, status, reduce_only, post_only, paired_order_id,
                    source_fill_quantity, cell_min_net_usdt,
                ),
            )
            if time_in_force is not None:
                connection.execute('UPDATE grid_orders SET time_in_force=%s WHERE id=%s',
                                   (time_in_force, order_id))
        return order_id

    def _link(self, run_id: Any, symbol: str, cycle: int, code: str, level: int | None) -> str:
        suffix = uuid.uuid4().hex[:5]
        level_text = "x" if level is None else str(level)
        return f"ch{str(run_id).replace('-', '')[:7]}{symbol[:6]}{cycle}{code}{level_text}{suffix}"[:36]

    def _place_cell(
        self, client: BybitClient, symbol_row: dict[str, Any], *, side: str,
        level_index: int, price: Any, paired_order_id: str | None = None,
        source_fill_quantity: Any = None, cell_min_net_usdt: Any = None,
        batch: list | None = None,
    ) -> None:
        role = "CELL_BUY" if side == "Buy" else "CELL_SELL"
        from .grid_position_build import gradual
        if gradual(symbol_row) and side=='Buy' and paired_order_id:
            # Natural flat completion belongs to lifecycle reconciliation, not
            # an immediate new entry in the cycle that just finished.
            if all(_size(p)==ZERO for p in client.position(symbol_row['symbol']).get('list',[])):
                return
        paused = side == "Buy" and self._buy_is_paused(symbol_row)
        if side == "Buy" and not paused:
            self._assert_new_live_exposure_enabled(symbol_row["run_id"])
        link = self._link(symbol_row["run_id"], symbol_row["symbol"], symbol_row["cycle_number"], side[0], level_index)
        if paired_order_id:
            with self.database.connect() as connection:
                if source_fill_quantity is None:
                    existing = connection.execute(
                        "SELECT id FROM grid_orders WHERE paired_order_id = %s LIMIT 1", (paired_order_id,),
                    ).fetchone()
                else:
                    existing = connection.execute(
                        "SELECT id FROM grid_orders WHERE paired_order_id = %s AND source_fill_quantity=%s AND status<>'POST_ONLY_REPLACED' LIMIT 1",
                        (paired_order_id,source_fill_quantity),
                    ).fetchone()
            if existing:
                return
        order_price = Decimal(str(price))
        shifted_response = None
        if paired_order_id:
            with self.database.connect() as c:
                shifted=c.execute('SELECT price,shift_response_price FROM grid_orders WHERE id=%s',(paired_order_id,)).fetchone()
            if shifted and shifted.get('shift_response_price') is not None:
                order_price=Decimal(str(shifted['shift_response_price']))
                shifted_response=shifted['price']
        response_price = None
        market_reentry = side == "Buy" and paired_order_id and symbol_row.get("buy_reentry_enabled") and allowed(symbol_row, "extra_buy")
        if side == "Buy" and paired_order_id and symbol_row.get("buy_trailing_enabled") and allowed(symbol_row, "shift_buy") and not market_reentry:
            with self.database.connect() as db:
                source = db.execute("SELECT b.* FROM grid_orders s JOIN grid_orders b ON b.id=s.paired_order_id WHERE s.id=%s AND s.run_id=%s AND s.symbol=%s AND s.cycle_number=%s", (paired_order_id,symbol_row["run_id"],symbol_row["symbol"],symbol_row["cycle_number"])).fetchone()
            if source and source.get("response_price") is not None:
                from .grid_buy_pause import exact_buy_fact
                source_fact, _ = exact_buy_fact(source,client.order_history(symbol_row["symbol"],order_link_id=source["order_link_id"]).get("list") or [])
                order_price, response_price = number(source_fact["price"],"accepted source BUY price"), source["response_price"]
        from .grid_pair_step import enabled as source_step_enabled
        if side == 'Buy' and paired_order_id and source_step_enabled(symbol_row):
            with self.database.connect() as connection:
                previous = connection.execute("SELECT * FROM grid_orders WHERE id=%s AND run_id=%s AND symbol=%s", (paired_order_id, symbol_row['run_id'], symbol_row['symbol'])).fetchone()
                origin = (connection.execute("SELECT * FROM grid_orders WHERE id=%s", (previous['paired_order_id'],)).fetchone()
                          if previous and previous.get('paired_order_id') else
                          connection.execute("SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='ENTRY'", (symbol_row['run_id'],symbol_row['symbol'],symbol_row['cycle_number'])).fetchone())
            if not origin or origin['status'] != 'FILLED':
                raise ValueError('The original BUY for pair re-entry is unconfirmed.')
            # Its source execution is validated again before any successor SELL.
            facts = client.order_history(symbol_row['symbol'], order_link_id=origin['order_link_id']).get('list') or []
            exact = [row for row in facts if str(row.get('orderId')) == str(origin['exchange_order_id']) and row.get('orderStatus') == 'Filled']
            if len(exact) != 1 or number(exact[0].get('avgPrice'), 'source entry') <= ZERO:
                raise ValueError('The actual pair re-entry BUY price is unconfirmed.')
            tick = next(row for row in client.instrument_info(symbol_row['symbol'])['list'] if row['symbol']==symbol_row['symbol'])['priceFilter']['tickSize']
            from .grid_pair_step import initial_ladder
            if not (origin['role']=='ENTRY' and initial_ladder(symbol_row)):
                order_price = _snap_down(number(exact[0]['avgPrice'], 'source entry'), number(tick, 'tick'))
        blocked_reason = None
        may_submit = True
        if side == "Sell":
            try:
                order_price, may_submit = self._live_safe_sell_target(
                    client, symbol_row, order_price, paired_order_id=paired_order_id,
                    level_index=level_index,
                    **({'source_fill_quantity':source_fill_quantity} if source_fill_quantity is not None else {}),
                )
            except (BybitError, ValueError, TypeError) as exc:
                if hasattr(exc, 'target_price'):
                    order_price = exc.target_price
                    blocked_reason = str(exc)
                # Fail closed: persist the intended response and retry only
                # after fresh position and tick-size facts are available.
                may_submit = False
        local_order_id = self._record_order(
            symbol_row, role=role, side=side, order_type="Limit",
            quantity=symbol_row["quantity_per_cell"], price=order_price,
            level_index=level_index, link_id=link, exchange_order_id=None,
            reduce_only=side == "Sell", post_only=True,
            status="BUY_PAUSED" if paused else "WAITING_POST_ONLY",
            paired_order_id=paired_order_id,
            source_fill_quantity=source_fill_quantity, cell_min_net_usdt=cell_min_net_usdt,
        )
        if blocked_reason:
            with self.database.connect() as connection:
                connection.execute('UPDATE grid_run_symbols SET error_text=%s WHERE run_id=%s AND symbol=%s',
                    (blocked_reason, symbol_row['run_id'], symbol_row['symbol']))
        if shifted_response is not None:
            with self.database.connect() as c:
                c.execute('UPDATE grid_orders SET shift_response_price=%s WHERE id=%s',(shifted_response,local_order_id))
        if response_price is not None:
            with self.database.connect() as db:
                db.execute("UPDATE grid_orders SET response_price=%s WHERE id=%s", (response_price,local_order_id))
        if paused or not may_submit:
            return
        if market_reentry:
            self._retry_waiting(client, symbol_row, dict(
                id=local_order_id,symbol=symbol_row['symbol'],side='Buy',
                quantity=symbol_row['quantity_per_cell'],price=order_price,
                level_index=level_index,paired_order_id=paired_order_id,
                order_link_id=link,reduce_only=False,
            ))
            return
        if source_fill_quantity is not None:
            self._retry_waiting(client, symbol_row, dict(
                id=local_order_id,symbol=symbol_row['symbol'],side=side,quantity=symbol_row['quantity_per_cell'],
                price=order_price,level_index=level_index,paired_order_id=paired_order_id,
                source_fill_quantity=source_fill_quantity,cell_min_net_usdt=cell_min_net_usdt,
                order_link_id=link,reduce_only=True,
            ))
            return
        from .grid_position_build import opening_protection
        if batch is not None and not opening_protection(symbol_row, side):
            # the first build of the grid was checked once at activation
            # (whole BUY ladder on the actual entry); its cells go out in packs, no per-cell check.
            batch.append(dict(id=local_order_id, side=side, quantity=_text(symbol_row["quantity_per_cell"]),
                              price=_text(order_price), order_link_id=link, reduce_only=side == "Sell"))
            return
        if side == 'Buy':
            from .grid_long_budget import admit
            if not admit(self,client,symbol_row,local_order_id,order_price,symbol_row['quantity_per_cell']):
                return
        self._mark_order(local_order_id, "SUBMISSION_UNCERTAIN")
        try:
            from .grid_position_build import opening_protection
            result = client.place_order(
                symbol=symbol_row["symbol"], side=side, order_type="Limit",
                quantity=_text(symbol_row["quantity_per_cell"]), price=_text(order_price),
                order_link_id=link, time_in_force="PostOnly", reduce_only=side == "Sell",
                **opening_protection(symbol_row, side),
            )
            exchange_order_id = result.get("orderId")
            status = "SUBMITTED" if exchange_order_id else "SUBMISSION_UNCERTAIN"
        except BybitError as exc:
            status = "WAITING_POST_ONLY" if exc.rejected or getattr(exc, "not_sent", False) else "SUBMISSION_UNCERTAIN"
            exchange_order_id = None
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_orders SET exchange_order_id = %s, status = %s, updated_at = now() WHERE id = %s",
                (exchange_order_id, status, local_order_id),
            )

    def _live_safe_sell_target(
        self, client: BybitClient, symbol_row: dict[str, Any], requested_price: Any,
        *, paired_order_id: str | None, level_index: int,
        source_fill_quantity: Any = None, tick_size: Any = None,
    ) -> tuple[Decimal, bool]:
        symbol = str(symbol_row["symbol"])
        positions = client.position(symbol).get("list") or []
        position = next(
            (row for row in positions if row.get("symbol") == symbol and _size(row) > ZERO),
            None,
        )
        if position is None:
            raise ValueError("The Grid SELL has no open position.")
        if str(position.get("positionIdx")) != "0" or position.get("side") != "Buy":
            raise ValueError("Grid SELL requires a confirmed one-way LONG.")
        with self.database.connect() as connection:
            run = connection.execute(
                "SELECT exchange_connection_id FROM grid_runs WHERE id = %s",
                (symbol_row["run_id"],),
            ).fetchone()
            sources = connection.execute(
                """SELECT * FROM grid_orders WHERE run_id = %s AND symbol = %s
                   AND cycle_number = %s AND side = 'Buy'
                   AND ((%s::uuid IS NOT NULL AND id = %s::uuid AND role IN ('ENTRY','CELL_BUY'))
                     OR (%s::uuid IS NULL AND role = 'ENTRY'))""",
                (symbol_row["run_id"], symbol, symbol_row["cycle_number"],
                 paired_order_id, paired_order_id, paired_order_id),
            ).fetchall()
            level = connection.execute(
                "SELECT price FROM grid_levels WHERE run_id = %s AND symbol = %s AND level_index = %s",
                (symbol_row["run_id"], symbol, level_index),
            ).fetchone()
        if not run or len(sources) != 1 or not level:
            raise ValueError("Exact source BUY and planned SELL level are required.")
        source = sources[0]
        source_quantity = source["quantity"]
        partial_cancelled = (source.get("status") == "BUY_PAUSE_CANCELLED"
                             or (source.get('trading_retired') and source.get('status') == 'CANCELLED'
                                 and source.get('executed_quantity') is not None
                                 and ZERO < source['executed_quantity'] < source['quantity']))
        if partial_cancelled:
            source_quantity = source.get("executed_quantity")
            if source_quantity is None or not ZERO < source_quantity < source["quantity"]:
                raise ValueError("Cancelled source BUY has no confirmed partial quantity.")
        if not source.get("exchange_order_id") or not source.get("order_link_id"):
            raise ValueError("Source BUY exchange identity is unconfirmed.")
        scope = Scope(getattr(client, "exchange", "BYBIT"), str(run["exchange_connection_id"]),
                      str(symbol_row["run_id"]), symbol, int(symbol_row["cycle_number"]))
        # Fully executed source facts are immutable. Cache exact executions only;
        # current fee-asset conversion and requested target are never cached.
        cache = getattr(self, "_sell_source_executions", {})
        self._sell_source_executions = cache
        key = (scope, str(source["exchange_order_id"]))
        executions = cache.get(key)
        partial_fact = None
        if source_fill_quantity is not None:
            if getattr(client,'exchange','') not in {'BINANCE','BYBIT'} or not symbol_row.get('partial_buy_sells_enabled'):
                raise ValueError('Partial BUY SELL policy is not enabled for this exchange/cycle.')
            history = client.order_history(symbol,order_link_id=str(source['order_link_id'])).get('list') or []
            from .grid_buy_pause import exact_buy_fact
            partial_fact, source_quantity = exact_buy_fact(source,history)
            if (partial_fact['orderStatus'] not in {'PartiallyFilled','Filled','Cancelled','Deactivated'}
                    or not ZERO < number(source_fill_quantity,'source allocation endpoint') <= source_quantity):
                raise ValueError('Partial source BUY allocation is not exchange-confirmed.')
            key = (scope,str(source['exchange_order_id']),source_quantity)
            executions = cache.get(key) if partial_fact['orderStatus']=='Filled' else None
        if executions is None:
            if partial_fact is not None:
                exact = [partial_fact]
            else:
                history = client.order_history(symbol, order_link_id=str(source["order_link_id"])).get("list") or []
                exact = [row for row in history if str(row.get("orderId") or "") == key[1]
                     and row.get("symbol") == symbol and row.get("side") == "Buy"
                     and (row.get("orderStatus") == "Filled" or
                          (partial_cancelled and row.get("orderStatus") in {"Cancelled", "Deactivated"}
                           and number(row.get("cumExecQty"), "partial source quantity") == source_quantity))]
            if len(exact) != 1:
                raise ValueError("Source BUY is not exchange-confirmed fully filled.")
            start = integer(exact[0].get("createdTime"), "source creation time")
            end = integer(exact[0].get("updatedTime"), "source fill time")
            result = client.execution_history_window(symbol, start_ms=start, end_ms=end)
            if result.get("historyComplete") is not True:
                raise ValueError("Source execution history is incomplete.")
            executions = tuple(normalize_execution(scope, row) for row in result["list"]
                               if str(row.get("orderId") or "") == key[1])
        marks = {}
        for asset in {item.fee_asset for item in executions if item.fee != ZERO} - {"USDT"}:
            if scope.exchange != "BINANCE" or asset != "BNB":
                raise ValueError("Source fee currency conversion is unavailable.")
            marks[asset] = client.mark_price("BNBUSDT").get("price")
        from .exchange.fee_evidence import require_fee
        confirmed_fees = require_fee(client, symbol, run.get('trading_mode'))
        closing_maker = max(number(confirmed_fees['makerFeeRate'],'confirmed maker'),
                            number(symbol_row['maker_fee_rate'],'saved maker'))
        floor = source_sell_floor(scope, key[1], executions,
            source_quantity=source_quantity, sell_quantity=symbol_row["quantity_per_cell"],
            minimum_net=symbol_row["min_net_profit_usdt"], maker_rate=closing_maker,
            fee_marks=marks,
            position_average=(position.get("avgPrice")
                if symbol_row.get("sell_strategy", "POSITION_AVERAGE") == "POSITION_AVERAGE" else None))
        if partial_fact is None or partial_fact['orderStatus']=='Filled':
            cache[key] = executions
        if tick_size is None:
            instruments = client.instrument_info(symbol).get("list") or []
            instrument = next((row for row in instruments if row.get("symbol") == symbol), None)
            tick_size = ((instrument or {}).get("priceFilter") or {}).get("tickSize")
        from .grid_pair_step import enabled as source_step_enabled, price as source_step_price, passive as source_step_passive, SourceStepBlocked
        if source_step_enabled(symbol_row):
            total = sum((item.quantity for item in executions), ZERO)
            actual_entry = sum((item.quote_quantity for item in executions), ZERO) / total
            from .grid_pair_step import initial_ladder, initial_steps
            steps = initial_steps(symbol_row,level_index,direction=1) if source['role']=='ENTRY' and initial_ladder(symbol_row) else 1
            target = source_step_price(actual_entry, symbol_row['geometry_parameters']['stepPct'], tick_size, direction=1, steps=steps)
            if target < floor:
                raise SourceStepBlocked('One step from the pair\'s own BUY price does not cover actual fees and minimum NET. The target is not moved farther away.', target)
            if target >= number(symbol_row['take_profit_price'], 'TP'):
                raise SourceStepBlocked('The exact pair target must be below the separate TP.', target)
            try:
                source_step_passive(target, client.orderbook(symbol, limit=1), direction=1)
            except ValueError as exc:
                raise SourceStepBlocked(str(exc), target) from exc
            return target, True
        strategy_floor = _strategy_sell_floor(symbol_row, floor, position.get("avgPrice"))
        average_basis = symbol_row.get("sell_strategy", "POSITION_AVERAGE") == "POSITION_AVERAGE"
        if average_basis:
            # Require both the frozen planned entry fee and the exact source's
            # conservative actual entry fee, without reintroducing its BUY price.
            strategy_floor = max(strategy_floor, floor)
        if average_basis and symbol_row.get('adaptive_ladder_enabled'):
            # The profit floor is the first rung, not the price of every SELL.
            # Predecessors already repriced in this run remain a spacing floor.
            with self.database.connect() as connection:
                ladder = connection.execute("""SELECT sells.id,sells.price FROM grid_orders sells
                    LEFT JOIN grid_orders source ON source.id=sells.paired_order_id
                    WHERE sells.run_id=%s AND sells.symbol=%s AND sells.cycle_number=%s AND sells.role='CELL_SELL'
                    AND sells.status=ANY(%s)
                    ORDER BY CASE WHEN source.buy_reentry_quote->>'kind'='AUTO_SELL_RESEED'
                        THEN source.price END NULLS FIRST,sells.created_at,sells.id""",
                    (symbol_row['run_id'],symbol,symbol_row['cycle_number'],
                     ['SUBMITTED','NEW','PARTIALLY_FILLED','WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED'])).fetchall()
                geometry = connection.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY price',
                                              (symbol_row['run_id'],symbol)).fetchall()
            from .grid_adaptive_ladder import sell_target, step_size
            strategy_floor = max(strategy_floor, number(position['avgPrice'],'average') + step_size(geometry))
            # Automatic replenishment belongs to the same position-average
            # ladder as every ordinary cell. The source remains an ownership /
            # execution-fee fact, never an independent purchase-price floor.
            strategy_floor = sell_target(strategy_floor, tick_size, geometry, ladder,
                                         symbol_row.get('_sell_ladder_order_id'))
        # A replenished pair keeps its own opening step and NET even when
        # position-average pricing would close below that new BUY.
        if (source.get('buy_reentry_quote') or {}).get('kind') == 'AUTO_SELL_RESEED':
            from .grid_replenishment import closing_target
            from .grid_adaptive_ladder import step_size
            with self.database.connect() as connection:
                geometry = connection.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY price',
                                              (symbol_row['run_id'], symbol)).fetchall()
            strategy_floor = max(strategy_floor, closing_target(source['price'], position['avgPrice'],
                symbol_row['quantity_per_cell'], step_size(geometry), symbol_row['min_net_profit_usdt'],
                closing_maker, symbol_row['taker_fee_rate'], tick_size,
                direction=1, paired=not average_basis))
        return _safe_sell_target(
            symbol_row,
            strategy_floor if average_basis else source.get("response_price") or level["price"],
            source_floor=strategy_floor, tick_size=tick_size,
        )

    def _reprice_open_cell_sells(
        self, client: BybitClient, symbol: dict[str, Any], position: dict[str, Any],
    ) -> None:
        """Reprice opted-in average SELLs from immutable geometry and exact BUY costs."""
        if symbol.get("sell_strategy") == "SOURCE_PAIRS_V1":
            return
        if symbol.get("sell_strategy") != "POSITION_AVERAGE":
            raise ValueError("Unknown Grid SELL strategy.")
        if not allowed(symbol, "shift_sell"):
            return
        with self.database.connect() as connection:
            local_rows = connection.execute(
                """SELECT sells.* FROM grid_orders sells
                   LEFT JOIN grid_orders source ON source.id=sells.paired_order_id
                   WHERE sells.run_id=%s AND sells.symbol=%s AND sells.cycle_number=%s
                   AND sells.role='CELL_SELL' AND sells.exchange_order_id IS NOT NULL
                   AND sells.status = ANY(%s)
                   ORDER BY CASE WHEN source.buy_reentry_quote->>'kind'='AUTO_SELL_RESEED'
                       THEN source.price END NULLS FIRST,sells.created_at,sells.id""",
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                 ["SUBMITTED", "NEW", "PARTIALLY_FILLED", "CANCEL_REQUESTED"]),
            ).fetchall()
        if not local_rows:
            return
        if (position.get("symbol") != symbol["symbol"] or position.get("side") != "Buy"
                or str(position.get("positionIdx")) != "0" or _size(position) <= ZERO):
            raise ValueError("Average-strategy SELL requires a confirmed one-way LONG.")
        instruments = client.instrument_info(symbol["symbol"]).get("list") or []
        instrument = next((row for row in instruments if row.get("symbol") == symbol["symbol"]), {})
        tick = (instrument.get("priceFilter") or {}).get("tickSize")
        open_rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
        by_id = {str(row.get("orderId")): row for row in open_rows}
        for local in local_rows:
            if local.get('manual_price'):
                continue  # Owner price remains fixed until this native order terminates.
            current = by_id.get(str(local["exchange_order_id"]))
            if not current:
                continue
            if (current.get("symbol") != symbol["symbol"] or current.get("side") != "Sell"
                    or current.get("reduceOnly") is not True
                    or current.get("orderLinkId") != local["order_link_id"]):
                raise ValueError("Average-strategy SELL ownership is unconfirmed.")
            if local.get("status") == "CANCEL_REQUESTED":
                self._ensure_position_protection(client, symbol, position)
                client.cancel_order(symbol["symbol"], order_id=str(local["exchange_order_id"]))
                continue
            remaining = _remaining_order_quantity(current)
            price = number(current.get("price"), "accepted SELL price")
            if remaining <= ZERO or price <= ZERO:
                continue
            pricing = dict(symbol, quantity_per_cell=remaining, _sell_ladder_order_id=local["id"])
            if local.get('cell_min_net_usdt') is not None:
                pricing['min_net_profit_usdt'] = local['cell_min_net_usdt']*remaining/local['quantity']
            if symbol.get('average_sell_reprice_enabled'):
                # Never feed a previously raised/market-retargeted SELL price back
                # as its own floor. Resolve immutable geometry and exact BUY costs,
                # with a fresh native average for each remaining allocation.
                try:
                    target, may_submit = self._live_safe_sell_target(
                        client, pricing, price, paired_order_id=local.get('paired_order_id'),
                        level_index=local['level_index'], tick_size=tick,
                        **({'source_fill_quantity':local['source_fill_quantity']}
                           if local.get('source_fill_quantity') is not None else {}),
                    )
                except (ValueError, TypeError) as exc:
                    # Parity with SHORT/Neutral: a source
                    # fact the exchange has not confirmed yet must not stop the coin. The
                    # SELL stays at its accepted native price; repricing retries next pass.
                    if hasattr(exc, 'target_price') or not self._demo_run(symbol['run_id']):
                        raise
                    self._symbol_wait(symbol, f'{LONG_WAIT_PREFIX}{exc}')
                    continue
                if target == price and may_submit:
                    # A lost amend response may leave the DB price stale. Fresh
                    # exact exchange identity proves the price; do not amend again.
                    if number(local['price'], 'saved SELL price') != price:
                        with self.database.connect() as connection:
                            connection.execute("UPDATE grid_orders SET price=%s, updated_at=now() WHERE id=%s", (price,local['id']))
                    continue
                if target < price:
                    if current.get('timeInForce') not in {'GTX','PostOnly'}:
                        raise ValueError('SELL repricing requires confirmed PostOnly execution.')
                    book = client.orderbook(symbol['symbol'],limit=1)
                    bid = number(book['b'][0][0], 'best bid')
                    ask = number(book['a'][0][0], 'best ask')
                    if not ZERO < bid < ask:
                        raise ValueError('SELL repricing requires a confirmed spread.')
                    # A maker SELL must not cross the bid. Use the observed ask,
                    # with no arbitrary offset and no market-only upward chasing.
                    if target <= bid:
                        target, may_submit = _safe_sell_target(pricing,ask,source_floor=target,tick_size=tick)
                    if target >= price and may_submit:
                        # Native identity/price also resolves a lost downward
                        # amend when its safe maker target remains at this ask.
                        if number(local['price'], 'saved SELL price') != price:
                            with self.database.connect() as connection:
                                connection.execute("UPDATE grid_orders SET price=%s, updated_at=now() WHERE id=%s", (price,local['id']))
                        continue
            else:
                # Existing cycles retain their frozen policy until opted in.
                floor = _strategy_sell_floor(pricing, price, position.get("avgPrice"))
                target, may_submit = _safe_sell_target(pricing, price, source_floor=floor, tick_size=tick)
                if target <= price:
                    continue
            if may_submit:
                client.amend_order(symbol["symbol"], order_id=str(local["exchange_order_id"]), price=_text(target))
                with self.database.connect() as connection:
                    connection.execute("UPDATE grid_orders SET price=%s, updated_at=now() WHERE id=%s", (target, local["id"]))
            else:
                # Retain exact identity and all partial fills for ordinary reconciliation.
                # Above-TP inventory is released to the existing final protection.
                self._ensure_position_protection(client, symbol, position)
                with self.database.connect() as connection:
                    connection.execute("UPDATE grid_orders SET status='CANCEL_REQUESTED', updated_at=now() WHERE id=%s", (local["id"],))
                client.cancel_order(symbol["symbol"], order_id=str(local["exchange_order_id"]))

    def _allocate_budget_margin(self, client, symbol, *, position=None):
        try:
            from .grid_startup_reserve import ensure
            if not ensure(self,client,symbol,symbol.get('reserve_first')):
                return 'UNCERTAIN'
            from .grid_progressive_reserve import enabled as progressive,protect_long
            if progressive(symbol):
                pending=protect_long(self,client,symbol)
                if pending:return pending
            return allocate_budget_margin(self.database, client, symbol, position=position)
        except (ValueError, KeyError, ArithmeticError, TypeError) as exc:
            # Missing/invalid facts cannot terminate the protected Grid.
            raise BybitError(f"Margin budget allocation pending review: {exc}") from exc

    def _activate_grid(self, client: BybitClient, symbol_row: dict[str, Any]) -> None:
        with self.database.connect() as connection:
            existing_cells = connection.execute(
                """
                SELECT role, level_index FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role IN ('CELL_BUY', 'CELL_SELL') AND paired_order_id IS NULL
                """,
                (symbol_row["run_id"], symbol_row["symbol"], symbol_row["cycle_number"]),
            ).fetchall()

        if not existing_cells:
            positions = client.position(symbol_row["symbol"]).get("list") or []
            position = next(
                (
                    row for row in positions
                    if row.get("symbol") == symbol_row["symbol"] and _size(row) > ZERO
                ),
                None,
            )
            if position is None:
                raise GridPositionNotVisible(
                    "Bybit did not return the open position after executing the entry."
                )
            actual_quantity = _size(position)
            planned_quantity = Decimal(str(symbol_row["initial_market_quantity"]))
            if actual_quantity != planned_quantity:
                raise GridActivationBlocked(
                    "The actual position volume differs from the volume approved by the calculator."
                )
            instruments = client.instrument_info(symbol_row["symbol"]).get("list") or []
            instrument = next(
                (row for row in instruments if row.get("symbol") == symbol_row["symbol"]), None,
            )
            tick_size = ((instrument or {}).get("priceFilter") or {}).get("tickSize")
            try:
                rebased = rebase_symbol_plan(
                    symbol_row,
                    average_entry=position.get("avgPrice"),
                    tick_size=tick_size,
                )
                from .grid_long_market_rebuild import market_buys
                rebased = market_buys(self.database, symbol_row, rebased, position, tick_size,
                                      half=buy_count(symbol_row), rebase=rebase_symbol_plan)
            except (TypeError, ValueError) as exc:
                raise GridActivationBlocked(str(exc)) from exc

            # Replace the temporary entry protection before any Grid cell is sent.
            # an activation retried every pass (e.g. waiting for free funds)
            # re-sent identical protection each time (new conditional order + delete of the old one).
            # If the exchange already shows exactly these TP/SL, nothing is sent.
            if not (getattr(client, '_pass_memo', None) is not None and _protection_matches(
                    self, client, symbol_row["symbol"], rebased)):
                client.set_trading_stop(
                    symbol_row["symbol"],
                    take_profit=_text(rebased["takeProfitPrice"]),
                    stop_loss=(
                        _text(rebased["stopLossPrice"])
                        if rebased["stopLossPrice"] is not None else None
                    ),
                )
            self._confirm_position_protection(
                client,
                symbol_row["symbol"],
                Decimal(str(rebased["takeProfitPrice"] or "0")),
                Decimal(str(rebased["stopLossPrice"] or "0")),
            )
            with self.database.connect() as connection:
                connection.execute(
                    "DELETE FROM grid_levels WHERE run_id = %s AND symbol = %s",
                    (symbol_row["run_id"], symbol_row["symbol"]),
                )
                connection.execute(
                    """
                    UPDATE grid_run_symbols SET
                        center_price = %s, lower_price = %s, upper_price = %s,
                        step_pct = %s, take_profit_price = %s, stop_loss_price = %s,
                        planned_stop_loss_risk_usdt = %s, tick_size = %s,
                        updated_at = now(), error_text = NULL
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (
                        rebased["centerPrice"], rebased["lowerPrice"], rebased["upperPrice"],
                        rebased["stepPct"], rebased["takeProfitPrice"],
                        rebased["stopLossPrice"], rebased["plannedStopLossRiskUsdt"],
                        tick_size, symbol_row["run_id"], symbol_row["symbol"],
                    ),
                )
                for index, price in enumerate(rebased["prices"]):
                    connection.execute(
                        "INSERT INTO grid_levels (run_id, symbol, level_index, price) VALUES (%s, %s, %s, %s)",
                        (symbol_row["run_id"], symbol_row["symbol"], index, price),
                    )
                from .grid_long_market_rebuild import save_proof
                save_proof(connection, symbol_row, rebased)
                total_risk = connection.execute(
                    "SELECT COALESCE(sum(planned_stop_loss_risk_usdt), 0) AS risk FROM grid_run_symbols WHERE run_id = %s",
                    (symbol_row["run_id"],),
                ).fetchone()["risk"]
                connection.execute(
                    "UPDATE grid_runs SET session_risk_usdt = GREATEST(session_risk_usdt, %s), updated_at = now() WHERE id = %s",
                    (total_risk, symbol_row["run_id"]),
                )

        with self.database.connect() as connection:
            symbol_row = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                (symbol_row["run_id"], symbol_row["symbol"]),
            ).fetchone()
            levels = connection.execute(
                "SELECT level_index, price FROM grid_levels WHERE run_id = %s AND symbol = %s ORDER BY level_index",
                (symbol_row["run_id"], symbol_row["symbol"]),
            ).fetchall()
            existing_cells = connection.execute(
                """
                SELECT role, level_index FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role IN ('CELL_BUY', 'CELL_SELL') AND paired_order_id IS NULL
                """,
                (symbol_row["run_id"], symbol_row["symbol"], symbol_row["cycle_number"]),
            ).fetchall()
        existing_keys = {(row["role"], row["level_index"]) for row in existing_cells}
        half = buy_count(symbol_row)
        # Freeze legacy entry inventory; new entries retain one lot for global TP.
        entry_quantity = Decimal(str(symbol_row["initial_market_quantity"]))
        cell_quantity = Decimal(str(symbol_row["quantity_per_cell"]))
        if cell_quantity <= ZERO or entry_quantity < cell_quantity:
            raise GridActivationBlocked("The starting entry does not cover one SELL cell.")
        tp_reserve = Decimal(str(symbol_row.get("initial_tp_reserve_quantity") or "0"))
        tp_only = (symbol_row.get("geometry_parameters") or {}).get("tpCellIncluded") and entry_quantity == tp_reserve == cell_quantity
        if tp_reserve < ZERO or (entry_quantity - tp_reserve < cell_quantity and not tp_only):
            raise GridActivationBlocked("The starting entry does not cover the SELL cell and the saved volume for TP.")
        entry_sell_cells = min(symbol_row["grid_count"] - half, int((entry_quantity - tp_reserve) // cell_quantity))
        # TP needs no margin: it goes out before the reserve / budget-margin step (Demo,).
        self._take_profit_first(client, symbol_row, tp_reserve, existing_cells)
        allocation_status = self._allocate_budget_margin(client, symbol_row)
        if allocation_status in {'SUBMITTING', 'UNCERTAIN', 'REJECTED'}:
            raise BybitError('Margin budget allocation has not been confirmed; additional BUY orders have not yet been placed.')
        if not existing_cells and (symbol_row.get('geometry_parameters') or {}).get('checkLongEntryLadder'):
            from .exchange.grid_margin import risk_facts, stable
            from .grid_flexible_cash import margin_mode
            from .grid_long_entry_risk import check_ladder
            try:
                symbol = symbol_row['symbol']
                position = next(row for row in client.position(symbol)['list'] if row.get('symbol') == symbol)
                if (position.get('side') != 'Buy' or str(position.get('positionIdx')) != '0'
                        or _size(position) != entry_quantity
                        or Decimal(str(position['avgPrice'])) != Decimal(str(symbol_row['center_price']))
                        or Decimal(str(position['leverage'])) != Decimal(str(symbol_row['leverage']))
                        or margin_mode(client, symbol) != 'ISOLATED_MARGIN'):
                    raise ValueError('The initial Isolated One-way LONG position has not been confirmed.')
                taker = Decimal(str(symbol_row['taker_fee_rate']))
                risk = risk_facts(client, symbol, position, instrument, taker)
                result = check_ladder(client, symbol, instrument, entry=position['avgPrice'],
                    initial_quantity=entry_quantity,
                    buy_prices=[level['price'] for level in reversed(levels) if level['level_index'] < half],
                    cell_quantity=cell_quantity, taker=taker, leverage=symbol_row['leverage'],
                    collateral=risk['collateral'], current_mark=position['markPrice'])
                fresh = next(row for row in client.position(symbol)['list'] if row.get('symbol') == symbol)
                if not stable(fresh, risk) or Decimal(str(fresh['markPrice'])) <= Decimal(str(levels[half - 1]['price'])):
                    raise ValueError('The position or Mark changed during the BUY ladder check.')
                if not result['passes']:
                    raise ValueError(result['message'])
            except (ValueError, ArithmeticError, KeyError, TypeError, StopIteration) as exc:
                raise GridActivationBlocked(str(exc) or 'The exchange has not confirmed the status of the position.') from exc
        from .grid_placement_priority import nearest_first
        batch = [] if self._first_build_batch(client, symbol_row, existing_keys) else None
        for level in nearest_first(levels, next(v['price'] for v in levels if v['level_index']==half), closing_side='Sell'):
            if level["level_index"] < half:
                if ("CELL_BUY", level["level_index"]) not in existing_keys:
                    self._place_cell(client, symbol_row, side="Buy", level_index=level["level_index"], price=level["price"], **({"batch": batch} if batch is not None else {}))
            elif half < level["level_index"] <= half + entry_sell_cells:
                if ("CELL_SELL", level["level_index"]) not in existing_keys:
                    self._place_cell(client, symbol_row, side="Sell", level_index=level["level_index"], price=level["price"], **({"batch": batch} if batch is not None else {}))
        if batch:
            self._send_batch(client, symbol_row, batch)
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_run_symbols SET status = 'RUNNING', updated_at = now() WHERE run_id = %s AND symbol = %s",
                (symbol_row["run_id"], symbol_row["symbol"]),
            )

    def _first_build_batch(self, client, symbol_row, existing_keys) -> bool:
        """packs only for the first build of a grid (no cell placed yet), Demo,
        and an exchange adapter that sends packs. Later single BUYs keep their budget check."""
        if existing_keys or not callable(getattr(client, 'place_orders_batch', None)):
            return False
        with self.database.connect() as connection:
            run = connection.execute("SELECT trading_mode FROM grid_runs WHERE id = %s", (symbol_row["run_id"],)).fetchone()
        # Demo: both exchanges. Live: Binance; Bybit packs on Live after their Demo check.
        # Bybit packs verified on Demo; Live on both exchanges.
        return bool(run) and run["trading_mode"] in ("DEMO", "LIVE")

    def _send_batch(self, client, symbol_row, batch) -> None:
        """Send prepared cells in packs (Binance 5, Bybit 10) in their centre-out order. A lost or unclear answer leaves
        the whole pack SUBMISSION_UNCERTAIN; the usual reconciliation checks each order by its link id."""
        size = int(getattr(client, "BATCH_LIMIT", 5))
        for start in range(0, len(batch), size):
            pack = batch[start:start + size]
            for item in pack:
                self._mark_order(item["id"], "SUBMISSION_UNCERTAIN")
            try:
                results = client.place_orders_batch(symbol_row["symbol"], pack)
            except BybitError as exc:
                if not (exc.rejected or getattr(exc, "not_sent", False)):
                    continue  # unclear: stays SUBMISSION_UNCERTAIN, nothing is resent
                results = [{"error": str(exc), "rejected": True}] * len(pack)
            with self.database.connect() as connection:
                for item, result in zip(pack, results):
                    if result.get("orderId"):
                        status, order_id = "SUBMITTED", result["orderId"]
                    else:
                        status, order_id = ("WAITING_POST_ONLY" if result.get("rejected") else "SUBMISSION_UNCERTAIN"), None
                    connection.execute(
                        "UPDATE grid_orders SET exchange_order_id = %s, status = %s, updated_at = now() WHERE id = %s",
                        (order_id, status, item["id"]),
                    )

    def _take_profit_first(self, client, symbol_row, tp_reserve, existing_cells) -> None:
        """right after entry the position is served first — the
        final TP order goes out before any cell, sized to its planned lot so that TP + SELL cells
        never exceed the position. Cells follow from the centre outwards. Demo; Live after yes."""
        if existing_cells or tp_reserve <= ZERO:
            return
        with self.database.connect() as connection:
            fresh = connection.execute(
                """SELECT s.*, r.trading_mode FROM grid_run_symbols s JOIN grid_runs r ON r.id = s.run_id
                   WHERE s.run_id = %s AND s.symbol = %s""",
                (symbol_row["run_id"], symbol_row["symbol"]),
            ).fetchone()
        if not fresh or fresh["trading_mode"] not in ("DEMO", "LIVE") or Decimal(str(fresh.get("take_profit_price") or "0")) <= ZERO:
            return
        rows = client.position(fresh["symbol"]).get("list") or []
        position = next((row for row in rows if row.get("symbol") == fresh["symbol"]), None)
        if _size(position) <= ZERO:
            return
        self._ensure_final_take_profit(client, fresh, position, quantity_override=tp_reserve)

    def _stop_all(self, command: dict[str, Any]) -> None:
        with self.database.connect() as connection:
            run=connection.execute('SELECT trading_mode FROM grid_runs WHERE id=%s',(command['run_id'],)).fetchone()
        if run and run['trading_mode']=='DEMO':
            if not command.get('stop_request_id'):
                raise ValueError('Refresh the stop confirmation: generation and revision are unconfirmed.')
            rows=GridRepository(self.database).begin_confirmed_stop(command)
        else:
            # Keep the existing Live/legacy row selection and state transition.
            with self.database.connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM grid_run_symbols WHERE run_id = %s AND status NOT IN ('STOPPED', 'STOPPED_BY_SL')",
                    (command["run_id"],),
                ).fetchall()
                connection.execute(
                    "UPDATE grid_runs SET status = 'STOPPING', stop_requested = true, updated_at = now() WHERE id = %s",
                    (command["run_id"],),
                )
        with self._client(str(command["user_id"]), run_id=str(command["run_id"])) as client:
            for row in rows:
                self._request_close(client, row, "STOP_ALL")

    def _stop_symbol(self, command: dict[str, Any], *, keep_position: bool) -> None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                (command["run_id"], command["symbol"]),
            ).fetchone()
        if not row:
            raise RuntimeError("The coin was not found in the active Grid session.")
        if row.get('status') in TERMINAL_SYMBOL_STATUSES:
            raise RuntimeError('This Grid is complete and does not manage a new position for the same ticker.')
        # Explicit STOP/KEEP only cancels orders and reduces/retains exposure.
        # A BUY pause must not prevent these user-requested safety actions.
        with self._client(str(command["user_id"]), run_id=str(command["run_id"])) as client:
            if keep_position:
                with self.database.connect() as connection:
                    owned=connection.execute("SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status=ANY(%s)",
                        (row['run_id'],row['symbol'],row['cycle_number'],list(RECONCILABLE_ORDER_STATUSES))).fetchall()
                for order in owned:
                    if order['role']=='FINAL_CLOSE' and order['order_type']=='Limit' and order['post_only']:
                        continue  # Preserve the exact native TP while retiring cells.
                    if order.get('exchange_order_id'):
                        self._mark_order(str(order['id']),'CANCEL_REQUESTED')
                        client.cancel_order(row['symbol'],order_id=str(order['exchange_order_id']))
                    elif order['status'] in {'SUBMISSION_UNCERTAIN','SUBMITTING','SUBMITTED'}:
                        raise RuntimeError('First reconcile the Grid submission with an unknown outcome; the request is not resubmitted.')
                    else:self._mark_order(str(order['id']),'CANCELLED')
            else:
                client.cancel_all_orders(row["symbol"])
            if keep_position:
                with self.database.connect() as connection:
                    connection.execute(
                        """UPDATE grid_run_symbols SET status = 'POSITION_ONLY', close_method = 'KEEP_POSITION', retained_native_tp_enabled=true,
                            auto_margin_retained_generation = CASE WHEN auto_margin_enabled THEN cycle_generation ELSE NULL END,
                            auto_margin_revision = auto_margin_revision + 1, auto_margin_observation = NULL,
                            updated_at = now() WHERE run_id = %s AND symbol = %s""",
                        (row["run_id"], row["symbol"]),
                    )
                    connection.execute(
                        "UPDATE grid_orders SET status = 'CANCEL_REQUESTED', updated_at = now() WHERE run_id = %s AND symbol = %s AND role <> 'FINAL_CLOSE' AND status = ANY(%s)",
                        (row["run_id"], row["symbol"], list(ACTIVE_ORDER_STATUSES)),
                    )
            else:
                self._request_close(client, row, command["command"])

    def _request_close(self, client: BybitClient, row: dict[str, Any], method: str) -> None:
        client.cancel_all_orders(row["symbol"])
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_orders SET status = 'CANCEL_REQUESTED', updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND status = ANY(%s)
                """,
                (
                    row["run_id"], row["symbol"], row["cycle_number"],
                    list(ACTIVE_ORDER_STATUSES),
                ),
            )
        positions = client.position(row["symbol"]).get("list") or []
        position = next((item for item in positions if item.get("symbol") == row["symbol"]), None)
        quantity = _size(position)
        if quantity > ZERO:
            client.set_trading_stop(row["symbol"], take_profit=None, stop_loss=None)
            link = self._link(row["run_id"], row["symbol"], row["cycle_number"], "C", None)
            result = client.place_order(
                symbol=row["symbol"], side="Sell", order_type="Market", quantity=_text(quantity),
                order_link_id=link, reduce_only=True,
            )
            self._record_order(
                row, role="FINAL_CLOSE", side="Sell", order_type="Market", quantity=quantity,
                price=None, level_index=None, link_id=link, exchange_order_id=result.get("orderId"),
                reduce_only=True, post_only=False, status="SUBMITTED",
            )
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols SET status = 'STOPPING', close_method = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s
                """,
                (method, row["run_id"], row["symbol"]),
            )

    def _restart_symbol(self, command: dict[str, Any]) -> None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                (command["run_id"], command["symbol"]),
            ).fetchone()
        if not row:
            raise RuntimeError("The coin was not found in the active Grid session.")
        if row.get('status') in TERMINAL_SYMBOL_STATUSES:
            raise RuntimeError('This Grid is complete and does not manage a new position for the same ticker.')
        if row.get("buy_paused"):
            raise RuntimeError("BUY on pause: first continue BUY or end Grid.")
        if row.get("cycle_limit") is not None and row["cycle_number"] - row.get("cycle_start_number", 0) + 1 >= row["cycle_limit"]:
            raise RuntimeError("The cycle limit has been reached. For a new launch, add a coin with a new limit.")
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET stop_after_cycle = false, updated_at = now()
                WHERE run_id = %s AND symbol = %s
                """,
                (row["run_id"], row["symbol"]),
            )
        with self._client(str(command["user_id"]), run_id=str(command["run_id"])) as client:
            self._request_close(client, row, "RESTART")
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_run_symbols SET status = 'RESTARTING', updated_at = now() WHERE run_id = %s AND symbol = %s",
                (row["run_id"], row["symbol"]),
            )

    def _set_cycle_policy(self, command: dict[str, Any], *, enabled: bool) -> None:
        symbol = str(command.get("symbol") or "") or None
        repository = GridRepository(self.database)
        if command.get('cycle_request_id'):
            changed = repository.apply_cycle_policy_request(command, enabled)
        else:
            with self.database.connect() as connection:
                run = connection.execute('SELECT trading_mode FROM grid_runs WHERE id=%s',
                                         (command['run_id'],)).fetchone()
            if run and run['trading_mode'] == 'DEMO':
                raise RuntimeError('The command has no confirmed generation. Refresh the cycle confirmation.')
            # The existing Live/legacy command path is intentionally unchanged.
            changed = repository.set_stop_after_cycle(
                str(command["user_id"]), str(command["run_id"]), enabled, symbol,
            )
        if not changed:
            raise RuntimeError("No active coins were found to change the continuation of cycles.")
        if enabled:
            for changed_symbol in changed:
                self._stop_before_new_entry_if_requested(
                    command["run_id"], changed_symbol,
                )

    def _monitor_runs(self) -> None:
        with self.database.connect() as connection:
            runs = connection.execute(
                """
                SELECT run.*, account.live_trading_enabled
                FROM grid_runs AS run
                JOIN exchange_connections AS account
                  ON account.id = run.exchange_connection_id
                WHERE run.status IN ('STARTING', 'RUNNING', 'STOPPING')
                   -- a run in ERROR whose symbol still holds a position
                   -- keeps its margin protection (the symbol tick only protects, no trading).
                   OR (run.status = 'ERROR' AND EXISTS (SELECT 1 FROM grid_run_symbols s
                       WHERE s.run_id = run.id AND s.status = 'ERROR'
                       AND (s.auto_margin_enabled OR s.auto_margin_state IS NOT NULL)))
                ORDER BY run.started_at
                """
            ).fetchall()
        for run in runs:
            try:
                with self.database.connect() as lock_connection:
                    locked = lock_connection.execute(
                        "SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked",
                        (str(run["id"]),),
                    ).fetchone()["locked"]
                    if locked:
                        if run["status"] == "ERROR":
                            self._protect_error_run(run)
                        else:
                            self._monitor_run(run)
            except Exception as exc:
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE grid_runs SET error_text = %s, updated_at = now() WHERE id = %s",
                        (str(exc), run["id"]),
                    )

    def _protect_error_run(self, run: dict[str, Any]) -> None:
        """ERROR stops trading, not money protection.
        Only the margin supervisor runs here: no orders, no restoration, no lifecycle."""
        with self.database.connect() as connection:
            symbols = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND status = 'ERROR' ORDER BY symbol", (run["id"],),
            ).fetchall()
        with self._client(str(run["user_id"]), run_id=str(run["id"])) as client:
            for symbol in symbols:
                try:
                    self._protect_error_symbol(client, run, symbol)
                except BybitError as exc:
                    with self.database.connect() as connection:
                        connection.execute(
                            "UPDATE grid_run_symbols SET error_text = %s, updated_at = now() WHERE run_id = %s AND symbol = %s",
                            (str(exc)[:2000], symbol["run_id"], symbol["symbol"]),
                        )

    def _protect_error_symbol(self, client: BybitClient, run: dict[str, Any], symbol: dict[str, Any]) -> bool:
        if symbol.get("status") != "ERROR" or not (symbol.get('auto_margin_enabled') or symbol.get('auto_margin_state')):
            return False
        positions = client.position(symbol["symbol"]).get("list") or []
        position = next((item for item in positions if item.get("symbol") == symbol["symbol"]), None)
        if _size(position) <= ZERO:
            return False
        from .grid_auto_margin import supervise_auto_margin
        scoped = dict(symbol, _auto_margin_spend_allowed=(run.get('trading_mode') != 'LIVE' or bool(run.get('live_trading_enabled'))))
        supervise_auto_margin(self.database, client, scoped, position)
        return True

    def _serve_urgent(self, current_run: dict[str, Any]) -> None:
        """a coin that is entering in another Demo session is served at the next
        coin boundary, not after the whole pass of this session (ADA waited 20 s for Bybit's pass
        between its entry and its TP). Demo and Live, each mode serves only its own mode's sessions."""
        if current_run.get('trading_mode') not in ('DEMO', 'LIVE') or getattr(self, '_urgent_active', False):
            return
        with self.database.connect() as connection:
            runs = connection.execute(
                """SELECT run.*, account.live_trading_enabled FROM grid_runs AS run
                   JOIN exchange_connections AS account ON account.id = run.exchange_connection_id
                   WHERE run.trading_mode = %s AND run.status IN ('STARTING', 'RUNNING') AND run.id <> %s
                     AND (run.trading_mode = 'DEMO' OR account.live_trading_enabled)
                     AND EXISTS (SELECT 1 FROM grid_run_symbols s WHERE s.run_id = run.id
                                 AND s.status IN ('STARTING', 'ENTERING'))
                   ORDER BY run.started_at""",
                (current_run['trading_mode'], current_run['id']),
            ).fetchall()
        for run in runs:
            try:
                with self.database.connect() as lock_connection:
                    if not lock_connection.execute(
                            "SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked", (str(run["id"]),)
                    ).fetchone()["locked"]:
                        continue
                    self._urgent_active = True
                    try:
                        self._monitor_run(run, only_entering=True)
                    finally:
                        self._urgent_active = False
            except Exception:
                import logging
                logging.getLogger(__name__).exception('urgent_entry_pass_failed run=%s', run['id'])

    def _monitor_run(self, run: dict[str, Any], *, only_entering: bool = False) -> None:
        with self.database.connect() as connection:
            symbols = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s ORDER BY symbol", (run["id"],),
            ).fetchall()
        if only_entering:
            symbols = [row for row in symbols if row["status"] in ENTRY_STATUSES]
        with self._client(str(run["user_id"]), run_id=str(run["id"])) as client:
            from .exchange.request_budget import timing_begin, timing_end
            for symbol in _entry_first(self.database, run, symbols):
                if not only_entering:
                    self._serve_urgent(run)
                timing_begin(f"{symbol['symbol']}:{symbol['status']}")
                # identical reads inside one coin's pass are reused (Demo; writes clear it).
                # Demo: both exchanges. Live: Binance; Bybit after its Demo check.
                # Live on both exchanges (Bybit Demo check done: 29 s entry, 9-17 s coin pass).
                _set_pass_memo(client, {} if run.get('trading_mode') in ('DEMO', 'LIVE') else None)
                try:
                    getattr(self, '_long_waits', set()).discard((str(symbol['run_id']), symbol['symbol']))
                    from .grid_order_cancel import reconcile_pending as reconcile_order_cancels
                    if reconcile_order_cancels(self,client,symbol):
                        continue  # Exact cancellation truth before automatic symbol/pair actions.
                    from .grid_order_price import reconcile_pending as reconcile_price_edits
                    if reconcile_price_edits(self,client,symbol):
                        continue  # Resolve the exact native amend before any automatic action.
                    from .grid_margin_return import reconcile as reconcile_return
                    with self.database.connect() as c:
                        pending_return=c.execute("SELECT * FROM grid_margin_returns WHERE run_id=%s AND symbol=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')",(run['id'],symbol['symbol'])).fetchone()
                    if pending_return and reconcile_return(self.database,client,symbol,pending_return)['status']!='DONE':
                        continue
                    from .grid_restoration import supervise as supervise_restoration
                    if supervise_restoration(self, client, run, symbol):
                        continue
                    self._monitor_symbol(client, run, symbol)
                except BybitError as exc:
                    # Exchange reads and cancellations are retryable. Keeping
                    # the current state lets the next worker pass reconcile it.
                    with self.database.connect() as connection:
                        connection.execute(
                            """
                            UPDATE grid_run_symbols SET error_text = %s, updated_at = now()
                            WHERE run_id = %s AND symbol = %s
                            """,
                            (
                                str(exc) if str(exc).startswith('Margin budget allocation pending review:')
                                else f"Temporary {'Binance' if getattr(client, 'exchange', 'BYBIT') == 'BINANCE' else 'Bybit'} error; worker will retry safely: {exc}",
                                symbol["run_id"], symbol["symbol"],
                            ),
                        )
                except Exception as exc:
                    self._symbol_error(str(run["id"]), symbol["symbol"], str(exc))
                else:
                    waits = getattr(self, '_long_waits', set())
                    if (str(symbol['run_id']), symbol['symbol']) in waits:
                        waits.discard((str(symbol['run_id']), symbol['symbol']))
                        continue  # This pass recorded a visible wait; keep it until a clean pass.
                    # A transient banner describes only the latest failed
                    # exchange pass. Remove it as soon as reconciliation works.
                    with self.database.connect() as connection:
                        connection.execute(
                            """
                            UPDATE grid_run_symbols SET error_text = NULL, updated_at = now()
                            WHERE run_id = %s AND symbol = %s
                              AND (error_text LIKE 'Temporary Bybit error;%%'
                                   OR error_text LIKE 'Temporary Binance error;%%'
                                   OR error_text LIKE 'Margin budget allocation pending review:%%'
                                   OR error_text LIKE 'Waiting for the exchange to confirm the source BUY;%%')
                            """,
                            (symbol["run_id"], symbol["symbol"]),
                        )
            timing_end()  # diagnostic: close the last coin's timing scope
            _set_pass_memo(client, None)
            if only_entering:
                return  # an urgent entry pass serves only the entering coins, no session-level actions
            # Per-symbol reconciliation can move STARTING/ENTERING to RUNNING,
            # or STOPPING to STOPPED. Session-level actions must use that fresh
            # state; the snapshot read before reconciliation is not safe for an
            # exchange write or a state transition.
            with self.database.connect() as connection:
                fresh_run = connection.execute(
                    """
                    SELECT run.*, account.live_trading_enabled
                    FROM grid_runs AS run
                    JOIN exchange_connections AS account
                      ON account.id = run.exchange_connection_id
                    WHERE run.id = %s
                    """,
                    (run["id"],),
                ).fetchone()
                fresh_symbols = connection.execute(
                    "SELECT * FROM grid_run_symbols WHERE run_id = %s ORDER BY symbol",
                    (run["id"],),
                ).fetchall()
            if fresh_run:
                if getattr(client, "exchange", "BYBIT") == "BINANCE":
                    for symbol in fresh_symbols:
                        if symbol["status"] in TERMINAL_SYMBOL_STATUSES or symbol["status"] == "RESTARTING":
                            client.clear_flat_protection(symbol["symbol"])
                self._monitor_session_protection(client, fresh_run, fresh_symbols)
        self._finish_run_if_terminal(str(run["id"]))

    def _monitor_session_protection(
        self, client: BybitClient, run: dict[str, Any], symbols: list[dict[str, Any]],
    ) -> None:
        with self.database.connect() as connection:
            config = connection.execute(
                "SELECT * FROM grid_account_configs WHERE user_id = %s AND exchange_connection_id = %s",
                (run["user_id"], run["exchange_connection_id"]),
            ).fetchone()
            archived = connection.execute(
                """
                SELECT COALESCE(sum(
                    grid_profit_usdt + COALESCE(final_close_pnl_usdt, 0)
                ), 0) AS realised
                FROM grid_completed_cycles
                WHERE run_id = %s
                """,
                (run["id"],),
            ).fetchone()
            archived_cycles = {
                (str(row["symbol"]), int(row["cycle_number"]))
                for row in connection.execute(
                    """
                    SELECT symbol, cycle_number FROM grid_completed_cycles
                    WHERE run_id = %s
                    """,
                    (run["id"],),
                ).fetchall()
            }
        if (
            not config
            or not config["session_profit_protection_enabled"]
            or str(run["status"]) != "RUNNING"
        ):
            return
        actions_ready = all(
            symbol["status"] in SESSION_PROTECTION_ACTIONABLE_STATUSES
            or symbol["status"] in TERMINAL_SYMBOL_STATUSES
            for symbol in symbols
        )
        current = Decimal(str(archived["realised"] or "0"))
        for symbol in symbols:
            if symbol["status"] in TERMINAL_SYMBOL_STATUSES:
                if (str(symbol["symbol"]), int(symbol["cycle_number"])) in archived_cycles:
                    continue
                current += Decimal(str(symbol["grid_profit_usdt"] or "0"))
                if symbol["final_close_pnl_usdt"] is not None:
                    current += Decimal(str(symbol["final_close_pnl_usdt"] or "0"))
                continue
            rows = client.position(symbol["symbol"]).get("list") or []
            position = next((item for item in rows if item.get("symbol") == symbol["symbol"]), None)
            quantity = _size(position)
            mark = Decimal(str((position or {}).get("markPrice") or "0"))
            average = Decimal(str((position or {}).get("avgPrice") or "0"))
            unrealised = Decimal(str((position or {}).get("unrealisedPnl") or "0"))
            taker = Decimal(str(symbol["taker_fee_rate"] or "0"))
            conservative_open_fees = quantity * (average + mark) * taker
            current += Decimal(str(symbol["grid_profit_usdt"] or "0")) + unrealised - conservative_open_fees
        risk = Decimal(str(run["session_risk_usdt"] or "0"))
        from .grid_session_profit import evaluate
        peak, floor, armed, enough_now = evaluate(
            current, risk, Decimal(str(run["session_peak_net_usdt"] or current)),
            config["session_profit_activation_risk_pct"], config["session_profit_retain_peak_pct"],
            config["session_profit_max_giveback_risk_pct"], config["session_enough_profit_usdt"],
        )
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_runs SET session_current_net_usdt = %s,
                    session_peak_net_usdt = %s, session_floor_usdt = %s,
                    session_protection_armed = %s, updated_at = now()
                WHERE id = %s
                """,
                (current, peak, floor if armed else None, armed, run["id"]),
            )
        # STARTING, ENTERING, RESTARTING and STOPPING are owned by their
        # dedicated reconciliation paths. The position facts above may still
        # update the read-only session estimate, but no session-level exchange
        # write is allowed until every non-terminal symbol is stable.
        if not actions_ready:
            return
        if enough_now and not run["enough_profit_triggered"]:
            for symbol in symbols:
                if symbol["status"] == "RUNNING":
                    client.cancel_all_orders(symbol["symbol"])
                    rows = client.position(symbol["symbol"]).get("list") or []
                    position = next(
                        (item for item in rows if item.get("symbol") == symbol["symbol"]),
                        None,
                    )
                    if _size(position) > ZERO:
                        self._ensure_position_protection(client, symbol, position or {})
                    with self.database.connect() as connection:
                        connection.execute(
                            """
                            UPDATE grid_run_symbols
                            SET status = 'POSITION_ONLY', close_method = 'ENOUGH_PROFIT',
                                updated_at = now()
                            WHERE run_id = %s AND symbol = %s AND status = 'RUNNING'
                            """,
                            (run["id"], symbol["symbol"]),
                        )
                        connection.execute(
                            """
                            UPDATE grid_orders
                            SET status = 'CANCEL_REQUESTED', updated_at = now()
                            WHERE run_id = %s AND symbol = %s
                              AND role IN ('CELL_BUY', 'CELL_SELL', 'FINAL_CLOSE')
                              AND status = ANY(%s)
                            """,
                            (run["id"], symbol["symbol"], list(ACTIVE_ORDER_STATUSES)),
                        )
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_runs
                    SET enough_profit_triggered = true,
                        enough_profit_triggered_at = COALESCE(enough_profit_triggered_at, now()),
                        updated_at = now()
                    WHERE id = %s AND enough_profit_triggered = false
                      AND NOT EXISTS (
                          SELECT 1 FROM grid_run_symbols
                          WHERE run_id = %s
                            AND status NOT IN ('POSITION_ONLY', 'STOPPED', 'STOPPED_BY_SL', 'ERROR')
                      )
                    """,
                    (run["id"], run["id"]),
                )
            return
        if armed and current <= floor:
            targets = [
                symbol for symbol in symbols
                if symbol["status"] in SESSION_PROTECTION_ACTIONABLE_STATUSES
            ]
            if not targets:
                return
            for symbol in targets:
                self._request_close(client, symbol, "SESSION_PROTECTION")
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_runs
                    SET status = 'STOPPING', stop_requested = true, updated_at = now()
                    WHERE id = %s AND status = 'RUNNING'
                    """,
                    (run["id"],),
                )

    def _monitor_symbol(self, client: BybitClient, run: dict[str, Any], symbol: dict[str, Any]) -> None:
        status = symbol["status"]
        if status == 'RUNNING' and (symbol.get('buy_streak_limit') or symbol.get('buy_pause_origin')=='STREAK'):
            from .grid_buy_streak import supervise
            supervise(self,client,run,symbol)

        if symbol.get("buy_pause_command_id") and status != "RUNNING":
            self._finish_command(symbol["buy_pause_command_id"], "The cycle is completed or the state of the Grid has changed.")
            with self.database.connect() as connection:
                connection.execute(
                    'UPDATE grid_run_symbols SET buy_pause_command_id = NULL WHERE run_id = %s AND symbol = %s',
                    (symbol["run_id"], symbol["symbol"]),
                )
        from .grid_extra_buy import reconcile_pending
        try:
            if symbol.get('extra_buy_pending_id') and reconcile_pending(self.database, client, symbol):
                return  # No replay or lifecycle rollover across uncertain extra exposure.
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            raise BybitError(f'Extra BUY is awaiting exchange confirmation: {exc}') from exc
        from .grid_sell_reseed import reconcile_before_lifecycle
        if reconcile_before_lifecycle(self, client, symbol):
            return  # Keep native fallback protection; never advance an ambiguous BUY.
        if status == "ERROR" and self._protect_error_symbol(client, run, symbol):
            # ERROR stops trading, not money protection.
            # A grid in ERROR must still be protected from liquidation.
            return
        if status in TERMINAL_SYMBOL_STATUSES:
            if getattr(client, "exchange", "BYBIT") == "BINANCE":
                client.clear_flat_protection(symbol["symbol"])
            return
        positions = client.position(symbol["symbol"]).get("list") or []
        position = next((item for item in positions if item.get("symbol") == symbol["symbol"]), None)
        quantity = _size(position)
        from .grid_position_build import gradual,seed_long_openings
        if gradual(symbol) and status=='RUNNING':
            if quantity==ZERO:
                with self.database.connect() as db:
                    has_fills=db.execute("SELECT 1 FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND (role='ENTRY' OR (role='CELL_BUY' AND status IN ('FILLED','PARTIALLY_FILLED'))) LIMIT 1",(symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone()
                if not has_fills:
                    seed_long_openings(self,client,symbol)
                    self._reconcile_cells(client,symbol,defer_pnl=True)
                    return
            else:
                self._ensure_position_protection(client,symbol,position)
        if quantity == ZERO and status in {"RUNNING", "RESTARTING", "STOPPING"}:
            if self._reconcile_liquidation(client, run, symbol):
                return
        if status == "POSITION_ONLY":
            # Margin protection must run before slower pair/TP reconciliation.
            if quantity > ZERO and (symbol.get('auto_margin_enabled') or symbol.get('auto_margin_state')):
                from .grid_auto_margin import supervise_auto_margin
                scoped = dict(symbol, _auto_margin_spend_allowed=(run.get('trading_mode') != 'LIVE' or bool(run.get('live_trading_enabled'))),
                              _blocked_activation_protection=True)  # Demo + Live
                position = supervise_auto_margin(self.database, client, scoped, position)
            # Query every unfinished pair, not just the last UI pointer. This
            # path also resolves pairs before a flat position ends its lifecycle.
            from .grid_lifebuoy import supervise as supervise_lifebuoy
            active_pairs = supervise_lifebuoy(self, client, run, symbol, position or {})
            if quantity == ZERO:
                from .grid_retained_adapter import finish_flat
                if finish_flat(self,client,symbol):return
                if active_pairs:
                    return
                if self._reconcile_liquidation(client, run, symbol):
                    return
            from .grid_cancel_destination import observe_retained
            observe_retained(self, client, symbol)
            from .grid_long_market_rebuild import retry as retry_market_activation
            if quantity > ZERO and retry_market_activation(self, client, symbol, quantity):
                return  # Demorebuild the ladder from the market instead of hanging
            if quantity > ZERO:
                self._ensure_final_take_profit(client, symbol, position or {})
            elif symbol.get("close_method") == "GRID_ACTIVATION_BLOCKED":
                if not self._reconcile_flat_entry_protection(client, run, symbol):
                    self._mark_flat_entry_reconciliation_pending(symbol)
            elif not (client.open_orders_for_symbol(symbol["symbol"]).get("list") or []):
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE grid_run_symbols
                        SET status = 'STOPPED', stopped_at = COALESCE(stopped_at, now()),
                            updated_at = now()
                        WHERE run_id = %s AND symbol = %s AND status = 'POSITION_ONLY'
                        """,
                        (symbol["run_id"], symbol["symbol"]),
                    )
            return
        if (
            str(run["trading_mode"]) == "LIVE"
            and not bool(run.get("live_trading_enabled", False))
            and status == "RUNNING"
        ):
            client.cancel_all_orders(symbol["symbol"])
            if quantity > ZERO:
                self._ensure_position_protection(client, symbol, position or {})
                next_status = "POSITION_ONLY"
            else:
                next_status = "STOPPED"
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_run_symbols
                    SET status = %s, close_method = 'LIVE_DISABLED',
                        error_text = %s, stopped_at = CASE WHEN %s = 'STOPPED' THEN now() ELSE stopped_at END,
                        updated_at = now()
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (
                        next_status,
                        "LIVE is turned off: new Grid orders are canceled; the open position is left with TP/SL."
                        if quantity > ZERO else "LIVE is disabled: no new position exposure was opened.",
                        next_status, symbol["run_id"], symbol["symbol"],
                    ),
                )
            return
        if status == "STARTING" and run.get('trading_mode') == 'DEMO':
            # the same Demo admission as START/START_SYMBOL. A journaled
            # same-cycle ENTRY is reconciled by the ENTERING branch below, never re-sent;
            # stop-requested or non-admissible runs create no exposure. Live is unchanged.
            admission, fresh = self._demo_entry_admission(
                symbol["run_id"], symbol["symbol"], run_statuses=DEMO_ENTRY_RUN_STATUSES,
            )
            if admission == "SKIP":
                return
            symbol = fresh
            if admission == "OWNED_ENTRY":
                status = "ENTERING"
        if status == "STARTING":
            self._enter_symbol(client, symbol)
            if run.get('trading_mode') not in ('DEMO', 'LIVE') or symbol.get('entry_price') is not None:  # Demo and Live
                return
            # no pass-long gap after a market entry (Demo) — serve the
            # new position in the same pass: TP and protection first, then the grid.
            with self.database.connect() as connection:
                symbol = connection.execute(
                    "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                    (symbol["run_id"], symbol["symbol"]),
                ).fetchone()
            if not symbol or symbol.get('status') != 'ENTERING':
                return
            status = 'ENTERING'
            positions = client.position(symbol["symbol"]).get("list") or []
            position = next((item for item in positions if item.get("symbol") == symbol["symbol"]), None)
            quantity = _size(position)
        if status == "ENTERING" and quantity > ZERO and run.get('trading_mode') in ('DEMO', 'LIVE') and (
                symbol.get('auto_margin_enabled') or symbol.get('auto_margin_state')):
            # Margin protection follows the position in every status.
            from .grid_auto_margin import supervise_auto_margin
            position = supervise_auto_margin(self.database, client, dict(
                symbol, _auto_margin_spend_allowed=True, _blocked_activation_protection=True), position)
        if status == "ENTERING":
            entry = self._latest_order(symbol, "ENTRY")
            entry_status = (self._delayed_entry_status(client, run, symbol, entry, position or {})
                            if entry and symbol.get("entry_price") is not None
                            else self._exchange_status(client, entry) if entry else "")
            if entry and entry_status == "Filled":
                self._mark_order(entry["id"], "FILLED")
                try:
                    self._activate_grid(client, symbol)
                except GridActivationBlocked as exc:
                    if self._reconcile_flat_entry_protection(client, run, symbol):
                        return
                    refreshed_positions = client.position(symbol["symbol"]).get("list") or []
                    refreshed_position = next(
                        (
                            row for row in refreshed_positions
                            if row.get("symbol") == symbol["symbol"] and _size(row) > ZERO
                        ),
                        None,
                    )
                    if refreshed_position is None:
                        self._mark_flat_entry_reconciliation_pending(symbol)
                        return
                    with self.database.connect() as connection:
                        connection.execute(
                            """
                            UPDATE grid_run_symbols
                            SET status = 'POSITION_ONLY', close_method = 'GRID_ACTIVATION_BLOCKED',
                                error_text = %s, updated_at = now()
                            WHERE run_id = %s AND symbol = %s
                            """,
                            (
                                f"The grid has not been created; position left with preliminary protection: {exc}",
                                symbol["run_id"], symbol["symbol"],
                            ),
                        )
                except BybitError as exc:
                    with self.database.connect() as connection:
                        connection.execute(
                            """
                            UPDATE grid_run_symbols SET error_text = %s, updated_at = now()
                            WHERE run_id = %s AND symbol = %s
                            """,
                            (
                                f"Reactivation of the grid is expected; pre-protection active: {exc}",
                                symbol["run_id"], symbol["symbol"],
                            ),
                        )
            return
        if status == "RESTARTING" and symbol.get("close_method") == "GRID_DOWNSIDE_PROTECTION":
            from .grid_downside_protection import continue_close, confirm_flat, state
            if quantity > ZERO:
                continue_close(self, client, run, symbol)
            else:
                try:
                    confirmed, may_restart = confirm_flat(self, client, symbol)
                except (ValueError, KeyError, TypeError, ArithmeticError, BybitError) as exc:
                    state(self, symbol, {"status": "UNCONFIRMED", "message": str(exc)})
                    return
                if confirmed:
                    if not may_restart:
                        with self.database.connect() as db:
                            db.execute("UPDATE grid_run_symbols SET status='STOPPING',close_method='STOP_LOSS' WHERE run_id=%s AND symbol=%s",
                                       (symbol['run_id'], symbol['symbol']))
                    self._finalize_symbol(client, run, {**symbol,
                        "close_method": symbol['close_method'] if may_restart else 'STOP_LOSS',
                        "downside_protection_state": {"status": "FLAT_CONFIRMED"}}, restart=may_restart)
            return
        if status in {"STOPPING", "RESTARTING"}:
            if quantity == ZERO:
                self._finalize_symbol(client, run, symbol, restart=status == "RESTARTING")
            return
        if status != "RUNNING":
            return
        protection = self._filled_protection(client, symbol)
        if protection:
            method = "STOP_LOSS" if "StopLoss" in str(protection.get("stopOrderType") or "") else "TAKE_PROFIT"
            client.cancel_all_orders(symbol["symbol"])
            close_order_id = str(protection.get("orderId") or "")
            close_pnl = self._closed_pnl_for_order(client, symbol["symbol"], close_order_id)
            stopped_at = _exchange_datetime(
                protection.get("updatedTime") or protection.get("execTime")
                or protection.get("createdTime")
            )
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_run_symbols
                    SET final_close_order_id = %s,
                        final_close_pnl_usdt = COALESCE(%s, final_close_pnl_usdt),
                        close_method = %s,
                        stopped_at = COALESCE(%s, stopped_at, now()), updated_at = now()
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (
                        close_order_id or None, close_pnl, method, stopped_at,
                        symbol["run_id"], symbol["symbol"],
                    ),
                )
            if quantity > ZERO:
                self._request_close(client, symbol, f"{method}_CLEANUP")
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE grid_run_symbols SET status = %s, close_method = %s, updated_at = now() WHERE run_id = %s AND symbol = %s",
                        ("STOPPING" if method == "STOP_LOSS" else "RESTARTING", method, symbol["run_id"], symbol["symbol"]),
                    )
            elif method == "STOP_LOSS":
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE grid_run_symbols SET status = 'STOPPED_BY_SL', stopped_at = now(), updated_at = now() WHERE run_id = %s AND symbol = %s",
                        (symbol["run_id"], symbol["symbol"]),
                    )
            else:
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE grid_run_symbols SET status = 'RESTARTING', updated_at = now()
                        WHERE run_id = %s AND symbol = %s
                        """,
                        (symbol["run_id"], symbol["symbol"]),
                    )
            return
        if self._filled_final_take_profit(client, symbol, quantity):
            return
        if quantity == ZERO:
            mark = Decimal(str((position or {}).get("markPrice") or "0"))
            stop = Decimal(str(symbol["stop_loss_price"] or "0"))
            if stop > ZERO and mark > ZERO and mark <= stop:
                client.cancel_all_orders(symbol["symbol"])
                with self.database.connect() as connection:
                    connection.execute(
                        """
                        UPDATE grid_run_symbols
                        SET status = 'STOPPED_BY_SL', close_method = 'STOP_LOSS',
                            stopped_at = now(), updated_at = now()
                        WHERE run_id = %s AND symbol = %s
                        """,
                        (symbol["run_id"], symbol["symbol"]),
                    )
                return
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_run_symbols
                    SET status = 'RESTARTING', close_method = 'GRID_CELLS',
                        error_text = NULL, updated_at = now()
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (symbol["run_id"], symbol["symbol"]),
                )
            return
        if symbol.get("opening_freeze_enabled"):
            # Opening freeze: freeze own BUYs before margin protection uses freed collateral.
            from .grid_long_freeze import supervise as supervise_opening_freeze
            supervise_opening_freeze(self, client, symbol, position)
        if symbol.get("auto_margin_enabled") or symbol.get("auto_margin_state"):
            from .grid_auto_margin import supervise_auto_margin
            position = supervise_auto_margin(self.database, client, symbol, position)
        # Catch an already known downside threshold before slower SELL repricing.
        guard_threshold = (symbol.get('downside_protection_state') or {}).get('triggerPrice')
        if (quantity > ZERO and symbol.get('downside_protection_enabled') and guard_threshold
                and Decimal(str((position or {}).get('markPrice') or '0')) <= Decimal(str(guard_threshold))):
            from .grid_downside_protection import supervise
            if supervise(self, client, run, symbol, position):
                return
        from .grid_sell_reseed import pending as reseed_pending
        if quantity > ZERO and reseed_pending(self.database, symbol):
            # Lifecycle, native protection, auto-margin and the known downside
            # trigger have already run. Resume this durable operation before
            # unrelated cell history or repricing delays its next native step.
            position = self._ensure_final_take_profit(client, symbol, position or {})
            self._supervise_buy_then_reseed(client, symbol, position)
            return
        self._reprice_open_cell_sells(client, symbol, position or {})
        self._supervise_buy_pause(client, symbol)
        # Exact order/fill and source-fee checks remain immediate. Historical
        # close NET must not sit ahead of restoring a TP-only working cell.
        self._reconcile_cells(client, symbol,
            defer_pnl=quantity == Decimal(str(symbol.get('initial_tp_reserve_quantity') or 0)))
        refreshed_positions = client.position(symbol["symbol"]).get("list") or []
        position = next(
            (
                item for item in refreshed_positions
                if item.get("symbol") == symbol["symbol"] and _size(item) > ZERO
            ),
            None,
        )
        quantity = _size(position)
        if quantity > ZERO and symbol.get("downside_protection_enabled"):
            from .grid_downside_protection import supervise
            if supervise(self, client, run, symbol, position):
                return
        if quantity > ZERO:
            position = self._ensure_final_take_profit(client, symbol, position or {})
            from .grid_pair_step import guard_long
            if not guard_long(self, client, symbol):
                return
            self._supervise_buy_then_reseed(client, symbol, position)
            from .grid_sell_reseed import pending as reseed_pending
            position = next((p for p in client.position(symbol['symbol']).get('list', [])
                             if p.get('symbol') == symbol['symbol'] and _size(p) > ZERO), None)
            if not position:
                return
            from .grid_buy_trailing import reserves_pending
            from .grid_buy_reentry import pending as reentry_pending
            if ((symbol.get("auto_margin_state") or {}).get("status") not in {"UNCERTAIN", "VERIFYING"}
                    and not reserves_pending(self.database, symbol)
                    and not reentry_pending(self.database, symbol)
                    and not reseed_pending(self.database, symbol)):
                self._allocate_budget_margin(client, symbol, position=position)
        if not self._has_active_current_cycle_cells(symbol):
            client.cancel_all_orders(symbol["symbol"])
            if quantity > ZERO:
                refreshed_positions = client.position(symbol["symbol"]).get("list") or []
                fallback_position = next(
                    (
                        item for item in refreshed_positions
                        if item.get("symbol") == symbol["symbol"] and _size(item) > ZERO
                    ),
                    position,
                )
                self._ensure_position_protection(client, symbol, fallback_position or {})
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_run_symbols
                    SET status = 'POSITION_ONLY', close_method = 'GRID_ORDERS_MISSING',
                        final_close_order_id = NULL, final_close_pnl_usdt = NULL,
                        error_text = NULL, updated_at = now()
                    WHERE run_id = %s AND symbol = %s AND status = 'RUNNING'
                    """,
                    (symbol["run_id"], symbol["symbol"]),
                )

    def _supervise_buy_then_reseed(self, client, symbol, position):
        """Confirm one BUY amendment before a fresh TP-only SELL reseed.

        Previously sent reseed operations keep reconciliation priority. Neither
        ambiguous amendments nor a blocked trail authorize a new acquisition.
        """
        from .grid_shift import unified, supervise as shift_ladder
        from .grid_ladder_repair import supervise as repair_ladder
        if repair_ladder(self, client, symbol, position):
            return  # Demo: one ladder move per pass; the repair goes first.
        if unified(symbol):
            from .grid_sell_reseed import advance, pending
            if pending(self.database,symbol):
                advance(self,client,symbol,position)
                return
            from .grid_buy_trailing import supervise as retire_trail, reserves_pending
            # Retire old unsent shift intentions; reconcile sent native writes.
            if reserves_pending(self.database,symbol):
                retire_trail(self,client,dict(symbol,buy_trailing_enabled=True),position)
                if reserves_pending(self.database,symbol):return
            shift_ladder(self,client,symbol,position)
            if supplementary_entry_allowed(symbol):
                advance(self,client,symbol,position)
            return
        from .grid_sell_reseed import advance as reseed_sell, pending as reseed_pending, enabled as reseed_enabled
        from .grid_buy_trailing import supervise as trail_buys, reserves_pending
        enabled = reseed_enabled(client, symbol) and supplementary_entry_allowed(symbol)
        if reseed_enabled(client, symbol) and reseed_pending(self.database, symbol):
            reseed_sell(self, client, symbol, position)
            return
        if symbol.get('buy_trailing_enabled'):
            try:
                trail_buys(self, client, symbol, position,
                    single_for_reseed=bool(enabled and position and
                        _size(position)==Decimal(str(symbol['initial_tp_reserve_quantity']))))
            except (BybitError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
                with self.database.connect() as db:
                    db.execute("UPDATE grid_run_symbols SET buy_trailing_state=%s WHERE run_id=%s AND symbol=%s AND cycle_number=%s",
                        (Jsonb({"status":"BLOCKED","message":f"Raising BUY orders awaits reconciliation: {exc}"}),symbol["run_id"],symbol["symbol"],symbol["cycle_number"]))
                return
            if reserves_pending(self.database, symbol):
                return
            with self.database.connect() as db:
                fresh = db.execute('SELECT buy_trailing_state FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                                   (symbol['run_id'],symbol['symbol'])).fetchone()
            if allowed(symbol, 'shift_buy') and (not fresh or (fresh.get('buy_trailing_state') or {}).get('status') in {'WAITING_FUNDS','BLOCKED','UNCERTAIN'}):
                return
        if enabled:
            # A maker fill can happen during amendment confirmation. The reseed
            # engine must see fresh inventory rather than the TP-only snapshot.
            current = next((p for p in client.position(symbol['symbol']).get('list', [])
                            if p.get('symbol') == symbol['symbol'] and _size(p)>ZERO), None)
            if current:
                reseed_sell(self, client, symbol, current)

    def _ensure_position_protection(
        self, client: BybitClient, symbol: dict[str, Any], position: dict[str, Any],
        *, include_take_profit: bool = True,
    ) -> dict[str, Any]:
        """Restore and confirm the saved Market fallback and emergency SL."""
        expected_tp = (
            Decimal(str(symbol["take_profit_price"] or "0"))
            if include_take_profit else ZERO
        )
        expected_sl = Decimal(str(symbol["stop_loss_price"] or "0"))
        actual_tp = Decimal(str(position.get("takeProfit") or "0"))
        actual_sl = Decimal(str(position.get("stopLoss") or "0"))
        if (actual_tp == expected_tp and actual_sl == expected_sl
                and not (expected_tp>ZERO and position.get('takeProfitScope')=='CURRENT_QUANTITY')
                and not (expected_sl>ZERO and position.get('stopLossScope')=='CURRENT_QUANTITY')):
            return position
        client.set_trading_stop(
            symbol["symbol"],
            take_profit=_text(expected_tp) if expected_tp > ZERO else None,
            stop_loss=_text(expected_sl) if expected_sl > ZERO else None,
        )
        return self._confirm_position_protection(
            client, symbol["symbol"], expected_tp, expected_sl,
        )

    def _confirm_position_protection(
        self, client: BybitClient, symbol: str,
        expected_tp: Decimal, expected_sl: Decimal,
    ) -> dict[str, Any]:
        """Require a fresh position snapshot with the exact requested TP/SL."""
        rows = client.position(symbol).get("list") or []
        confirmed = next(
            (item for item in rows if item.get("symbol") == symbol and _size(item) > ZERO),
            None,
        )
        if confirmed is None:
            raise BybitError("Bybit did not confirm open position after TP/SL recovery")
        confirmed_tp = Decimal(str(confirmed.get("takeProfit") or "0"))
        confirmed_sl = Decimal(str(confirmed.get("stopLoss") or "0"))
        if confirmed_tp != expected_tp or confirmed_sl != expected_sl:
            raise BybitError("Bybit did not confirm the restored TP/SL")
        return confirmed

    def _latest_final_take_profit(self, symbol: dict[str, Any]) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT * FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role = 'FINAL_CLOSE' AND order_type = 'Limit' AND post_only = true
                ORDER BY (id::text=%s) DESC, created_at DESC LIMIT 1
                """,
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"],str((symbol.get("native_tp_state") or {}).get("orderId") or "")),
            ).fetchone()

    def _ensure_final_take_profit(
        self, client: BybitClient, symbol: dict[str, Any], position: dict[str, Any],
        quantity_override: Decimal | None = None,
    ) -> dict[str, Any]:
        """Adapt the ordinary journal to shared native TP rules for retained inventory."""
        if symbol.get('status')=='POSITION_ONLY' and not symbol.get('retained_native_tp_enabled'):
            return self._ensure_position_protection(client,symbol,position)
        if symbol.get('status')=='POSITION_ONLY':
            from .grid_retained_adapter import supervise
            return supervise(self,client,symbol,position)
        expected_price = Decimal(str(symbol["take_profit_price"] or "0"))
        if expected_price <= ZERO or _size(position) <= ZERO:
            return self._ensure_position_protection(client, symbol, position)

        open_rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
        from .grid_final_settle import settle as settle_finals
        settle_finals(self, client, symbol, open_rows)  # Demoobsolete revisions
        with self.database.connect() as connection:
            cell_rows = connection.execute(
                """
                SELECT exchange_order_id FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role = 'CELL_SELL' AND exchange_order_id IS NOT NULL
                  AND status = ANY(%s)
                """,
                (
                    symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                    list(ACTIVE_ORDER_STATUSES),
                ),
            ).fetchall()
        cell_ids = {
            str(row["exchange_order_id"])
            for row in cell_rows if row.get("exchange_order_id")
        }
        reserved = [
            row for row in open_rows
            if str(row.get("orderId") or "") in cell_ids
            and row.get("side") == "Sell"
            and row.get("reduceOnly") is True
        ]
        desired_quantity = _final_take_profit_quantity(_size(position), reserved)
        if quantity_override is not None:
            # TP-first at activation: the planned TP lot before any SELL cell.
            desired_quantity = min(_size(position), quantity_override)
        from .grid_retained_adapter import _partial_reservation
        desired_quantity = max(ZERO,desired_quantity-_partial_reservation(self.database,symbol))
        current = self._latest_final_take_profit(symbol)
        current_id = str((current or {}).get("exchange_order_id") or "")
        current_link = str((current or {}).get("order_link_id") or "")
        current_open = next(
            (
                row for row in open_rows
                if (current_id and str(row.get("orderId") or "") == current_id)
                or (current_link and str(row.get("orderLinkId") or "") == current_link)
            ),
            None,
        )
        if current_open is not None:
            same_price = Decimal(str(current_open.get("price") or "0")) == expected_price
            live_quantity = _remaining_order_quantity(current_open)
            same_quantity = live_quantity == desired_quantity
            if desired_quantity > ZERO and same_price and same_quantity:
                if current and (
                    str(current.get("exchange_order_id") or "")
                    != str(current_open.get("orderId") or "")
                    or current.get("status") != "NEW"
                    or Decimal(str(current.get("price") or "0")) != expected_price
                    or Decimal(str(current.get("quantity") or "0")) != live_quantity
                ):
                    with self.database.connect() as connection:
                        connection.execute(
                            """
                            UPDATE grid_orders
                            SET exchange_order_id = %s, price = %s, quantity = %s,
                                status = 'NEW', updated_at = now()
                            WHERE id = %s
                            """,
                            (
                                current_open.get("orderId"), expected_price,
                                live_quantity, current["id"],
                            ),
                        )
                return self._ensure_position_protection(
                    client, symbol, position, include_take_profit=False,
                )

        if (current or {}).get("status") == "SUBMISSION_UNCERTAIN" and current_open is None:
            return self._ensure_position_protection(client, symbol, position)

        # Any replacement starts from the exchange-owned Market fallback.
        position = self._ensure_position_protection(client, symbol, position)
        if current_open is not None:
            try:
                client.cancel_order(
                    symbol["symbol"], order_id=str(current_open.get("orderId") or ""),
                )
            except BybitError:
                # The fresh fallback is already confirmed. A subsequent pass
                # re-reads the exact order before any replacement is attempted.
                return position
            if current:
                self._mark_order(str(current["id"]), "CANCEL_REQUESTED")
            open_rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []

        with self.database.connect() as connection:
            manual_rows = connection.execute("SELECT exchange_order_id FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='PARTIAL_CLOSE'",
                (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
        owned_ids = cell_ids | ({current_id} if current_id else set()) | {str(o['exchange_order_id']) for o in manual_rows if o.get('exchange_order_id')}
        external_reduce_only_sell = any(
            row.get("side") == "Sell"
            and row.get("reduceOnly") is True
            and str(row.get("orderType") or "").lower() == "limit"
            and str(row.get("orderId") or "") not in owned_ids
            for row in open_rows
        )
        if desired_quantity <= ZERO or external_reduce_only_sell:
            return position

        link = self._link(
            symbol["run_id"], symbol["symbol"], symbol["cycle_number"], "T", None,
        )
        local_id = self._record_order(
            symbol, role="FINAL_CLOSE", side="Sell", order_type="Limit",
            quantity=desired_quantity, price=expected_price, level_index=None,
            link_id=link, exchange_order_id=None, reduce_only=True, post_only=True,
            status="SUBMISSION_UNCERTAIN",
        )
        exchange_order_id = ""
        uncertain = True
        try:
            result = client.place_order(
                symbol=symbol["symbol"], side="Sell", order_type="Limit",
                quantity=_text(desired_quantity), price=_text(expected_price),
                order_link_id=link, time_in_force="PostOnly", reduce_only=True,
            )
            exchange_order_id = str(result.get("orderId") or "")
        except BybitError as exc:
            uncertain = not exc.rejected
            history = client.order_history(symbol["symbol"], link).get("list") or []
            recovered = next(
                (row for row in history if row.get("orderLinkId") == link), None,
            )
            exchange_order_id = str((recovered or {}).get("orderId") or "")
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_orders SET exchange_order_id = %s, status = %s, updated_at = now() WHERE id = %s",
                (
                    exchange_order_id or None,
                    "SUBMITTED" if exchange_order_id else "SUBMISSION_UNCERTAIN" if uncertain else "REJECTED",
                    local_id,
                ),
            )
        if not exchange_order_id:
            return position

        confirmed_rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
        confirmed = next(
            (
                row for row in confirmed_rows
                if str(row.get("orderId") or "") == exchange_order_id
                or str(row.get("orderLinkId") or "") == link
            ),
            None,
        )
        if (
            confirmed is None
            or Decimal(str(confirmed.get("price") or "0")) != expected_price
            or _remaining_order_quantity(confirmed) != desired_quantity
        ):
            try:
                client.cancel_order(symbol["symbol"], order_id=exchange_order_id)
            except BybitError:
                pass
            self._mark_order(local_id, "CANCEL_REQUESTED")
            return position
        self._mark_order(local_id, "NEW")
        return self._ensure_position_protection(
            client, symbol, position, include_take_profit=False,
        )

    def _filled_final_take_profit(
        self, client: BybitClient, symbol: dict[str, Any], quantity: Decimal,
    ) -> bool:
        order = self._latest_final_take_profit(symbol)
        if not order or self._exchange_status(client, order) != "Filled":
            return False
        close_order_id = str(order.get("exchange_order_id") or "")
        closed_rows = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
        exact = next(
            (row for row in closed_rows if str(row.get("orderId") or "") == close_order_id),
            None,
        )
        order_status, close_pnl = _close_fact_state(exact)
        self._mark_order(str(order["id"]), order_status, close_pnl)
        client.cancel_all_orders(symbol["symbol"])
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET final_close_order_id = %s,
                    final_close_pnl_usdt = COALESCE(%s, final_close_pnl_usdt),
                    close_method = 'TAKE_PROFIT', updated_at = now()
                WHERE run_id = %s AND symbol = %s
                """,
                (
                    close_order_id or None, close_pnl,
                    symbol["run_id"], symbol["symbol"],
                ),
            )
        if quantity > ZERO:
            self._request_close(client, symbol, "TAKE_PROFIT_CLEANUP")
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_run_symbols SET status = 'RESTARTING', close_method = 'TAKE_PROFIT', updated_at = now() WHERE run_id = %s AND symbol = %s",
                (symbol["run_id"], symbol["symbol"]),
            )
        return True

    def _has_active_current_cycle_cells(self, symbol: dict[str, Any]) -> bool:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT count(*) AS active FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role IN ('CELL_BUY', 'CELL_SELL') AND status = ANY(%s)
                """,
                (
                    symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                    list(ACTIVE_ORDER_STATUSES | {"BUY_PAUSED", "PAUSE_CANCEL_REQUESTED"}),
                ),
            ).fetchone()
        return int(row["active"] or 0) > 0

    def _cancel_and_confirm_flat(self, client: BybitClient, symbol: dict[str, Any]) -> None:
        """Cancel Grid orders and require an empty fresh exchange snapshot."""
        open_rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
        if not open_rows:
            # A completed flat cycle needs no exchange write merely to advance
            # its local lifecycle.  This matters for read-only recovery of a
            # stop-after-cycle that finished while CoinHelm was unattended.
            return
        client.cancel_all_orders(symbol["symbol"])
        with self.database.connect() as connection:
            owned_ids = {
                str(row["exchange_order_id"])
                for row in connection.execute(
                    """
                    SELECT exchange_order_id FROM grid_orders
                    WHERE run_id = %s AND symbol = %s AND exchange_order_id IS NOT NULL
                    """,
                    (symbol["run_id"], symbol["symbol"]),
                ).fetchall()
            }
        for row in open_rows:
            order_id = str(row.get("orderId") or "")
            if order_id and order_id in owned_ids:
                try:
                    client.cancel_order(symbol["symbol"], order_id=order_id)
                except BybitError:
                    # A just-cancelled order may reject the exact retry. The
                    # following fresh snapshot remains authoritative.
                    pass
        remaining = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
        if remaining:
            raise BybitError(
                f"Bybit still reports {len(remaining)} open orders; new entry is blocked."
            )

    def _sync_symbol_orders(self, client: BybitClient, symbol: dict[str, Any]) -> None:
        """Backfill terminal exchange facts before leaving a flat cycle."""
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND status = ANY(%s)
                ORDER BY created_at
                """,
                (symbol["run_id"], symbol["symbol"], list(RECONCILABLE_ORDER_STATUSES)),
            ).fetchall()
        # Demo STOP_SYMBOL only; None keeps every other path unchanged.
        from .grid_stop_fill_facts import StopFillJournal
        stop_fill_journal = StopFillJournal.open(self.database, client, symbol)
        closed_rows = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
        closed_by_order = {
            str(row.get("orderId")): _close_fact_state(row)
            for row in closed_rows if row.get("orderId")
        }
        if stop_fill_journal is not None:
            # closed PnL naming an owned BUY is no BUY fill fact; block before any write.
            stop_fill_journal.reject_buy_close_facts(rows, set(closed_by_order))
        for order in rows:
            exchange_id = str(order.get("exchange_order_id") or "")
            close_fact = closed_by_order.get(exchange_id)
            if close_fact is not None:
                order_status, close_pnl = close_fact
                self._mark_order(str(order["id"]), order_status, close_pnl)
                continue
            history = client.order_history(
                symbol["symbol"], str(order.get("order_link_id") or ""),
            ).get("list") or []
            verified_buy_status = None
            if stop_fill_journal is not None:
                # Read-only native fact -> executed_quantity, before any status write.
                verified_buy_status = stop_fill_journal.observe(order, history)
            exact = next(
                (
                    row for row in history
                    if row.get("orderLinkId") == order.get("order_link_id")
                    or (exchange_id and row.get("orderId") == exchange_id)
                ),
                None,
            )
            exchange_status = str((exact or {}).get("orderStatus") or "")
            if exchange_status == "Filled":
                next_status = "FILLED_PNL_PENDING" if order["side"] == "Sell" else "FILLED"
                self._mark_order(str(order["id"]), next_status)
            elif exchange_status in {"Cancelled", "Rejected", "Deactivated"}:
                self._mark_order(str(order["id"]), exchange_status.upper())
            elif exchange_status == "PartiallyFilledCanceled" and verified_buy_status == exchange_status:
                # only a Demo STOP_SYMBOL owned BUY whose partial fill was just journaled.
                self._mark_order(str(order["id"]), "CANCELLED")
        if stop_fill_journal is not None:
            stop_fill_journal.recheck_prior_terminal()
        self._refresh_cell_totals(str(symbol["run_id"]), str(symbol["symbol"]))

    def _reconcile_aged_out_cancelled_final_orders(
        self, client: BybitClient, symbol: dict[str, Any],
        confirmed_final: dict[str, Any], closed_rows: list[dict[str, Any]],
    ) -> int:
        """Resolve obsolete Bybit TP revisions after their history ages out.

        Missing order history alone is not a terminal fact.  The fallback is
        intentionally narrow: a later owned final close must have exact PnL,
        the position and complete open-order snapshot must both be empty, and
        the obsolete revision must be young enough to remain covered by the
        complete seven-day closed-PnL query.  No exchange write is issued.
        """
        if getattr(client, "exchange", "BYBIT") != "BYBIT":
            return 0
        confirmed_exchange_id = str(confirmed_final.get("exchange_order_id") or "")
        closed_ids = {
            str(row.get("orderId"))
            for row in closed_rows if row.get("orderId")
        }
        if not confirmed_exchange_id or confirmed_exchange_id not in closed_ids:
            return 0
        positions = client.position(symbol["symbol"]).get("list") or []
        if any(
            row.get("symbol") == symbol["symbol"] and _size(row) > ZERO
            for row in positions
        ):
            return 0
        open_rows = client.open_orders_for_symbol(symbol["symbol"]).get("list") or []
        if open_rows:
            return 0
        with self.database.connect() as connection:
            candidates = connection.execute(
                """
                SELECT id, exchange_order_id, order_link_id
                FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role = 'FINAL_CLOSE' AND status = 'CANCEL_REQUESTED'
                  AND exchange_order_id IS NOT NULL
                  AND created_at < %s
                  AND created_at >= now() - interval '7 days'
                ORDER BY created_at
                """,
                (
                    symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                    confirmed_final["created_at"],
                ),
            ).fetchall()
        reconciled = 0
        for order in candidates:
            exchange_id = str(order.get("exchange_order_id") or "")
            if exchange_id in closed_ids:
                continue
            history = client.order_history(
                symbol["symbol"], str(order.get("order_link_id") or ""),
            ).get("list") or []
            exact = next(
                (
                    row for row in history
                    if row.get("orderLinkId") == order.get("order_link_id")
                    or (exchange_id and row.get("orderId") == exchange_id)
                ),
                None,
            )
            if exact is not None:
                continue
            with self.database.connect() as connection:
                changed = connection.execute(
                    """
                    UPDATE grid_orders
                    SET status = 'CANCELLED', updated_at = now()
                    WHERE id = %s AND status = 'CANCEL_REQUESTED'
                    RETURNING id
                    """,
                    (order["id"],),
                ).fetchone()
            if changed:
                reconciled += 1
        return reconciled

    def _backfill_kept_position_closes(self) -> None:
        """Read-only recovery of protection fills after Keep on either exchange."""
        now = time.monotonic()
        if now < getattr(self, "_next_kept_close_backfill_at", 0.0):
            return
        self._next_kept_close_backfill_at = now + 10.0
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT pending.*, r.user_id, r.exchange_connection_id
                FROM (
                    SELECT s.run_id, s.symbol, s.cycle_number, s.started_at,
                           s.stopped_at, s.close_method, s.updated_at, false AS archived,
                           s.take_profit_price::text, s.stop_loss_price::text
                    FROM grid_run_symbols s
                    WHERE s.status = 'STOPPED' AND s.close_method = 'KEEP_POSITION'
                    UNION ALL
                    SELECT c.run_id, c.symbol, c.cycle_number, c.started_at,
                           c.stopped_at, c.close_method, c.updated_at, true AS archived,
                           c.plan_snapshot->>'take_profit_price',
                           c.plan_snapshot->>'stop_loss_price'
                    FROM grid_completed_cycles c
                    WHERE c.close_method = 'KEEP_POSITION' AND NOT EXISTS (
                        SELECT 1 FROM grid_run_symbols s
                        WHERE s.run_id = c.run_id AND s.symbol = c.symbol
                          AND s.cycle_number = c.cycle_number
                          AND s.close_method = 'KEEP_POSITION'
                    )
                ) pending JOIN grid_runs r ON r.id = pending.run_id
                WHERE r.exchange IN ('BINANCE', 'BYBIT')
                ORDER BY pending.updated_at LIMIT 100
                """
            ).fetchall()
        for symbol in rows:
            try:
                with self._client(str(symbol["user_id"]), connection_id=str(symbol["exchange_connection_id"])) as client:
                    # A kept position can close by liquidation as well as TP/SL.
                    # Serialize recovery with normal lifecycle/start commands.
                    if not symbol.get('archived'):
                        with self.database.connect() as recovery_lock:
                            locked = recovery_lock.execute(
                                'SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked',
                                (str(symbol['run_id']),)).fetchone()['locked']
                            if not locked:
                                continue
                            current = recovery_lock.execute(
                                """SELECT s.*, r.exchange_connection_id
                                   FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
                                   WHERE s.run_id=%s AND s.symbol=%s AND s.cycle_number=%s
                                     AND s.status='STOPPED' AND s.close_method='KEEP_POSITION'""",
                                (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchone()
                            if not current:
                                continue
                            if self._reconcile_liquidation(client,
                                    {'exchange_connection_id': current['exchange_connection_id']},
                                    current, recover_kept=True):
                                continue
                            self._record_kept_protection_fill(client, symbol)
                    else:
                        self._record_kept_protection_fill(client, symbol)
            except Exception:
                # History availability must not change a terminal trading state.
                continue

    def _record_kept_protection_fill(self, client: BybitClient, symbol: dict[str, Any]) -> bool:
        # An archived cycle may be reconciled while a newer cycle is open.
        # Its immutable stop time, rather than today's position, bounds the fill.
        if not symbol.get("archived") and any(
            abs(_size(row)) > ZERO for row in client.position(symbol["symbol"]).get("list") or []
        ):
            return False
        rows = client.order_history(symbol["symbol"]).get("list") or []
        started_ms = int(symbol["started_at"].timestamp() * 1000)
        stopped_ms = int(symbol["stopped_at"].timestamp() * 1000)
        bybit = getattr(client, "exchange", "BYBIT") == "BYBIT"
        def owned_protection(row: dict[str, Any]) -> bool:
            if not bybit:
                return str(row.get("protectionOrderLinkId") or row.get("orderLinkId") or "").startswith(
                    "chtp" if row.get("stopOrderType") == "TakeProfit" else "chsl")
            # Bybit's Full-position protection has no custom client ID.
            # Require the saved trigger, Full close and creation in this cycle.
            saved = _confirmed_closed_pnl(symbol.get(
                "take_profit_price" if row.get("stopOrderType") == "TakeProfit"
                else "stop_loss_price"))
            return (row.get("tpslMode") == "Full"
                    and row.get("closeOnTrigger") is True
                    and started_ms <= int(row.get("createdTime") or 0) <= stopped_ms
                    and saved is not None and saved > ZERO
                    and _confirmed_closed_pnl(row.get("triggerPrice")) == saved)
        matches = [row for row in rows
                   if row.get("symbol") == symbol["symbol"]
                   and row.get("orderStatus") == "Filled" and row.get("side") == "Sell"
                   and row.get("stopOrderType") in {"TakeProfit", "StopLoss"}
                   and row.get("reduceOnly") is True
                   and owned_protection(row)
                   and started_ms <= int(row.get("updatedTime") or 0) <= stopped_ms]
        if not matches or (bybit and len(matches) != 1):
            return False
        fact = max(matches, key=lambda row: int(row["updatedTime"]))
        order_id = str(fact.get("orderId") or "")
        quantity = Decimal(str(fact.get("cumExecQty") or "0"))
        price = Decimal(str(fact.get("avgPrice") or "0"))
        if (not order_id or order_id.startswith("algo:")
                or not quantity.is_finite() or not price.is_finite()
                or quantity <= ZERO or price <= ZERO):
            return False
        pnl = self._closed_pnl_for_order(client, symbol["symbol"], order_id)
        order_status = "FILLED"
        if pnl is None:
            closed_rows = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
            exact_close = next(
                (row for row in closed_rows if str(row.get("orderId") or "") == order_id),
                None,
            )
            order_status, pnl = _close_fact_state(exact_close)
        method = "KEEP_POSITION_TAKE_PROFIT" if fact["stopOrderType"] == "TakeProfit" else "KEEP_POSITION_STOP_LOSS"
        closed_at = _exchange_datetime(fact["updatedTime"])
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO grid_orders (id, run_id, symbol, cycle_number,
                    exchange_order_id, order_link_id, role, side, order_type,
                    price, quantity, status, reduce_only, post_only, closed_pnl_usdt,
                    created_at, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,'FINAL_CLOSE','Sell','Market',%s,%s,
                    %s,true,false,%s,%s,%s)
                ON CONFLICT (order_link_id) DO NOTHING
                """,
                (str(uuid.uuid4()), symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                 order_id, fact.get("orderLinkId") or f"chkeep-{order_id}", price, quantity, order_status,
                 pnl, closed_at, closed_at),
            )
            connection.execute(
                """
                UPDATE grid_run_symbols SET final_close_order_id = %s,
                    final_close_pnl_usdt = COALESCE(%s, final_close_pnl_usdt),
                    close_method = %s, stopped_at = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND status = 'STOPPED' AND close_method = 'KEEP_POSITION'
                """,
                (order_id, pnl, method, closed_at, symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
            )
            connection.execute(
                """
                UPDATE grid_completed_cycles SET final_close_order_id = %s,
                    final_close_pnl_usdt = COALESCE(%s, final_close_pnl_usdt),
                    close_method = %s, stopped_at = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND close_method = 'KEEP_POSITION'
                """,
                (order_id, pnl, method, closed_at, symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
            )
        return True

    def _backfill_terminal_grid_pnl(self) -> None:
        """Recover delayed Bybit closed-PnL facts without issuing exchange writes."""
        now = time.monotonic()
        if now < getattr(self, "_next_terminal_pnl_backfill_at", 0.0):
            return
        self._next_terminal_pnl_backfill_at = now + 10.0
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT orders.*, runs.user_id, runs.exchange_connection_id
                FROM grid_orders AS orders
                JOIN grid_runs AS runs ON runs.id = orders.run_id
                LEFT JOIN grid_run_symbols AS current
                  ON current.run_id = orders.run_id
                 AND current.symbol = orders.symbol
                 AND current.cycle_number = orders.cycle_number
                LEFT JOIN grid_completed_cycles AS completed
                  ON completed.run_id = orders.run_id
                 AND completed.symbol = orders.symbol
                 AND completed.cycle_number = orders.cycle_number
                WHERE orders.role = 'FINAL_CLOSE'
                  AND orders.exchange_order_id IS NOT NULL
                  AND orders.closed_pnl_usdt IS NULL
                  AND orders.status = ANY(%s)
                  AND orders.created_at >= now() - interval '7 days'
                  AND (
                      current.status IN ('STOPPING', 'STOPPED', 'STOPPED_BY_SL', 'ERROR')
                      OR completed.run_id IS NOT NULL
                  )
                ORDER BY orders.created_at
                LIMIT 100
                """,
                (list(ACTIVE_ORDER_STATUSES | {"FILLED", "CANCEL_REQUESTED"}),),
            ).fetchall()
        grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for row in rows:
            key = (
                str(row["user_id"]), str(row.get("exchange_connection_id") or ""),
                str(row["symbol"]),
            )
            grouped.setdefault(key, []).append(row)
        for (user_id, connection_id, symbol), pending in grouped.items():
            try:
                with self._client(
                    user_id, connection_id=connection_id or None,
                ) as client:
                    facts = client.closed_pnl_for_symbol(symbol).get("list") or []
                    closed_ids = {
                        str(fact.get("orderId"))
                        for fact in facts if fact.get("orderId")
                    }
                    history_by_local_id: dict[str, list[dict[str, Any]]] = {}
                    for order in pending:
                        exchange_id = str(order.get("exchange_order_id") or "")
                        if exchange_id in closed_ids:
                            continue
                        try:
                            history_by_local_id[str(order["id"])] = client.order_history(
                                symbol, str(order.get("order_link_id") or ""),
                            ).get("list") or []
                        except (BybitError, RuntimeError):
                            history_by_local_id[str(order["id"])] = []
            except (BybitError, RuntimeError):
                continue
            closed_by_order = {
                str(row.get("orderId")): _close_fact_state(row)
                for row in facts if row.get("orderId")
            }
            affected_cycles: dict[tuple[str, str, int], str | None] = {}
            for order in pending:
                exchange_id = str(order.get("exchange_order_id") or "")
                close_fact = closed_by_order.get(exchange_id)
                cycle_key = (
                    str(order["run_id"]), str(order["symbol"]),
                    int(order["cycle_number"]),
                )
                affected_cycles.setdefault(cycle_key, None)
                if close_fact is not None:
                    order_status, close_pnl = close_fact
                    self._mark_order(str(order["id"]), order_status, close_pnl)
                    affected_cycles[cycle_key] = exchange_id
                    continue
                history = history_by_local_id.get(str(order["id"]), [])
                exact = next(
                    (
                        fact for fact in history
                        if fact.get("orderLinkId") == order.get("order_link_id")
                        or (exchange_id and fact.get("orderId") == exchange_id)
                    ),
                    None,
                )
                exchange_status = str((exact or {}).get("orderStatus") or "")
                if exchange_status == "Filled":
                    self._mark_order(str(order["id"]), "FILLED_PNL_PENDING")
                elif exchange_status in {"Cancelled", "Rejected", "Deactivated"}:
                    self._mark_order(str(order["id"]), exchange_status.upper())
            for (run_id, cycle_symbol, cycle_number), fallback_id in affected_cycles.items():
                self._refresh_final_close_totals(
                    run_id, cycle_symbol, cycle_number, fallback_id,
                )

    def _filled_protection(
        self, client: BybitClient, symbol: dict[str, Any], *, not_before_ms: int | None = None,
    ) -> dict[str, Any] | None:
        started_at = symbol.get("started_at")
        started_ms = (
            not_before_ms
            if not_before_ms is not None
            else int(started_at.timestamp() * 1000) if started_at else 0
        )
        rows = client.order_history(symbol["symbol"]).get("list") or []
        matches = [
            row for row in rows
            if row.get("orderStatus") == "Filled"
            and row.get("stopOrderType") in {"TakeProfit", "StopLoss", "PartialTakeProfit", "PartialStopLoss"}
            and int(row.get("createdTime") or 0) >= started_ms
        ]
        return max(matches, key=lambda row: int(row.get("updatedTime") or row.get("createdTime") or 0), default=None)

    def _reconcile_flat_entry_protection(
        self, client: BybitClient, run: dict[str, Any], symbol: dict[str, Any],
    ) -> bool:
        """Finish a cycle whose attached entry protection already made it flat.

        A filled Market entry and its Full-position TP/SL can both complete
        before the worker observes the position.  Only an exact protection
        order and closed-PnL fact for the whole entered quantity may advance
        that flat cycle; otherwise ENTERING remains retryable and no new
        exposure is created.
        """
        positions = client.position(symbol["symbol"]).get("list") or []
        if any(
            row.get("symbol") == symbol["symbol"] and _size(row) > ZERO
            for row in positions
        ):
            return False
        entry = self._latest_order(symbol, "ENTRY")
        entry_started_ms = None
        if entry:
            entry_rows = client.order_history(
                symbol["symbol"], str(entry.get("order_link_id") or ""),
            ).get("list") or []
            exchange_entry = next(
                (
                    row for row in entry_rows
                    if row.get("orderLinkId") == entry.get("order_link_id")
                    or (
                        entry.get("exchange_order_id")
                        and row.get("orderId") == entry.get("exchange_order_id")
                    )
                ),
                None,
            )
            if exchange_entry:
                try:
                    candidate_ms = int(exchange_entry.get("createdTime") or 0)
                    entry_started_ms = candidate_ms if candidate_ms > 0 else None
                except (TypeError, ValueError):
                    entry_started_ms = None
        protection = self._filled_protection(
            client, symbol, not_before_ms=entry_started_ms,
        )
        if not protection:
            return False
        order_id = str(protection.get("orderId") or "")
        stop_type = str(protection.get("stopOrderType") or "")
        if not order_id or stop_type not in {
            "TakeProfit", "PartialTakeProfit", "StopLoss", "PartialStopLoss",
        }:
            return False
        closed_rows = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
        exact = next(
            (row for row in closed_rows if str(row.get("orderId") or "") == order_id),
            None,
        )
        if exact is None:
            return False
        try:
            closed_quantity = Decimal(str(exact.get("qty") or "0"))
            entered_quantity = Decimal(str(symbol["initial_market_quantity"]))
        except (InvalidOperation, KeyError, TypeError, ValueError):
            return False
        close_status, close_pnl = _close_fact_state(exact)
        if close_status == "FILLED_PNL_PENDING":
            return False
        if (
            closed_quantity != entered_quantity
            or str(exact.get("side") or "") != "Sell"
        ):
            return False

        method = "STOP_LOSS" if "StopLoss" in stop_type else "TAKE_PROFIT"
        next_status = "STOPPED_BY_SL" if method == "STOP_LOSS" else "RESTARTING"
        stopped_at = _exchange_datetime(
            exact.get("updatedTime") or protection.get("updatedTime")
            or exact.get("createdTime") or protection.get("createdTime")
        )
        with self.database.connect() as connection:
            updated = connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = %s, final_close_order_id = %s,
                    final_close_pnl_usdt = %s, close_method = %s,
                    stopped_at = COALESCE(%s::timestamptz, stopped_at, now()),
                    error_text = NULL, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND (
                      status = 'ENTERING'
                      OR (status = 'POSITION_ONLY'
                          AND close_method = 'GRID_ACTIVATION_BLOCKED')
                  )
                RETURNING *
                """,
                (
                    next_status, order_id, close_pnl, method, stopped_at,
                    symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                ),
            ).fetchone()
        if not updated:
            return True
        if method == "STOP_LOSS":
            client.cancel_all_orders(symbol["symbol"])
            return True
        self._finalize_symbol(client, run, updated, restart=True)
        return True

    def _mark_flat_entry_reconciliation_pending(self, symbol: dict[str, Any]) -> None:
        """Keep a flat filled entry retryable until exact close evidence arrives."""
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = 'ENTERING', close_method = NULL,
                    error_text = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND (
                      status = 'ENTERING'
                      OR (status = 'POSITION_ONLY'
                          AND close_method = 'GRID_ACTIVATION_BLOCKED')
                  )
                """,
                (
                    "The entry filled and the position is already closed. CoinHelm waits for the exact Bybit result before completing the cycle.",
                    symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                ),
            )

    def _closed_pnl_for_order(self, client: BybitClient, symbol: str, order_id: str) -> Decimal | None:
        if not order_id:
            return None
        rows = client.closed_pnl_for_symbol(symbol).get("list") or []
        exact = next((row for row in rows if row.get("orderId") == order_id), None)
        return _confirmed_closed_pnl(exact.get("closedPnl")) if exact else None

    def _latest_order(self, symbol: dict[str, Any], role: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT * FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s AND role = %s
                ORDER BY created_at DESC LIMIT 1
                """,
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"], role),
            ).fetchone()

    def _exchange_status(self, client: BybitClient, order: dict[str, Any]) -> str:
        rows = client.order_history(order["symbol"], order["order_link_id"]).get("list") or []
        match = next((row for row in rows if row.get("orderLinkId") == order["order_link_id"]), None)
        if match and match.get("orderId") and not order.get("exchange_order_id"):
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE grid_orders SET exchange_order_id = %s, updated_at = now() WHERE id = %s",
                    (str(match["orderId"]), order["id"]),
                )
            order["exchange_order_id"] = str(match["orderId"])
        # Rule parity: the owner's change on the exchange is accepted. Active orders are
        # read from the open-orders list (the order history does not hold them).
        from .grid_owner_amend import accept, accept_open
        if not (match and accept(self.database, order, match)):
            accept_open(self.database, client, order)
        return str((match or {}).get("orderStatus") or "")

    def _mark_order(self, order_id: str, status: str, closed_pnl: Any = None) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_orders SET status = %s, closed_pnl_usdt = COALESCE(%s, closed_pnl_usdt), updated_at = now() WHERE id = %s",
                (status, closed_pnl, order_id),
            )

    def _reconcile_cells(self, client: BybitClient, symbol: dict[str, Any], *, defer_pnl=False) -> None:
        with self.database.connect() as connection:
            orders = connection.execute(
                """
                SELECT * FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role IN ('CELL_BUY', 'CELL_SELL') AND status = ANY(%s)
                  AND NOT trading_retired
                ORDER BY created_at
                """,
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                 list(RECONCILABLE_ORDER_STATUSES | {"CANCELLED", "REJECTED"})),
            ).fetchall()
            missing_pnl = connection.execute(
                """
                SELECT * FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND role = 'CELL_SELL'
                  AND status = 'FILLED' AND closed_pnl_usdt IS NULL
                ORDER BY created_at
                """,
                (symbol["run_id"], symbol["symbol"]),
            ).fetchall()
            levels = {
                row["level_index"]: row["price"]
                for row in connection.execute(
                    "SELECT level_index, price FROM grid_levels WHERE run_id = %s AND symbol = %s",
                    (symbol["run_id"], symbol["symbol"]),
                ).fetchall()
            }
        if symbol.get('buy_reentry_enabled'):
            # Recover a crash after persisting the SELL fill but before journaling
            # its sole replacement. Existing paired intentions suppress duplicates.
            with self.database.connect() as connection:
                orphaned = connection.execute("""SELECT s.* FROM grid_orders s
                    WHERE s.run_id=%s AND s.symbol=%s AND s.cycle_number=%s
                      AND s.role='CELL_SELL' AND s.status=ANY(%s)
                      AND NOT s.trading_retired AND NOT s.manual_cancelled
                      AND COALESCE(s.buy_reentry_quote->>'noReentry','false')<>'true'
                      AND NOT EXISTS (SELECT 1 FROM grid_orders b WHERE b.paired_order_id=s.id)
                    ORDER BY s.created_at""", (symbol['run_id'],symbol['symbol'],symbol['cycle_number'],
                                              ['FILLED','FILLED_PNL_PENDING','FILLED_NET_UNCONFIRMED'])).fetchall()
            seen = {str(o['id']) for o in orders}
            orders.extend(o for o in orphaned if str(o['id']) not in seen)
        closed_by_order: dict[str, tuple[str, Decimal | None]] = {}
        from .grid_partial_buys import reconcile_partial_buys
        try:
            partial_handled = reconcile_partial_buys(self,client,symbol,levels)
        except (ValueError,TypeError,KeyError,ArithmeticError) as exc:
            raise BybitError(f'Partial BUY orders await reconciliation before placing a SELL: {exc}') from exc
        if not defer_pnl and (missing_pnl or any(order["side"] == "Sell" for order in orders)):
            facts = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
            closed_by_order = {
                str(row.get("orderId")): _close_fact_state(row)
                for row in facts if row.get("orderId")
            }
        for order in missing_pnl:
            close_fact = closed_by_order.get(str(order.get("exchange_order_id") or ""))
            if close_fact is not None:
                order_status, close_pnl = close_fact
                self._mark_order(str(order["id"]), order_status, close_pnl)
        from .grid_placement_priority import prioritize_waiting_slots
        if any(o['status']=='WAITING_POST_ONLY' for o in orders):
            orders = prioritize_waiting_slots(orders, symbol['center_price'], closing_side='Sell')
        for order in orders:
            if str(order['id']) in partial_handled:
                continue
            if order["side"] == "Buy" and symbol.get("buy_paused") and order["status"] in ACTIVE_ORDER_STATUSES:
                # Pause owns BUY cancellation/fill races. Normal reconciliation
                # must not discard a partial fill or resurrect a cancelled BUY.
                continue
            if order["status"] in {"CANCELLED", "REJECTED"}:
                if order.get("manual_cancelled"):
                    continue  # Owner retired this exact intention; fills remain accounted.
                from .grid_sell_recovery import queue_recovery
                if queue_recovery(self, client, symbol, order):
                    continue
                self._queue_post_only_replacement(client, symbol, order)
                continue
            if (symbol.get('buy_reentry_enabled') and order['side']=='Sell' and not order.get('manual_cancelled')
                    and not (order.get('buy_reentry_quote') or {}).get('noReentry')
                    and order['status'] in {'FILLED','FILLED_PNL_PENDING','FILLED_NET_UNCONFIRMED'}):
                target_index=order['level_index']-1
                self._place_cell(client,dict(symbol,quantity_per_cell=order['quantity']),
                    side='Buy',level_index=target_index,price=levels[target_index],paired_order_id=str(order['id']))
                if order['status']=='FILLED':
                    continue
            if order["status"] == "FILLED_PNL_PENDING":
                close_fact = closed_by_order.get(str(order.get("exchange_order_id") or ""))
                if close_fact is not None:
                    order_status, close_pnl = close_fact
                    self._mark_order(str(order["id"]), order_status, close_pnl)
                continue
            if order["status"] == "WAITING_POST_ONLY":
                self._retry_waiting(client, symbol, order)
                continue
            exchange_status = self._exchange_status(client, order)
            if exchange_status == "Filled":
                close_pnl = None
                close_status = "FILLED"
                if order["side"] == "Sell" and order["exchange_order_id"]:
                    close_fact = closed_by_order.get(str(order["exchange_order_id"]))
                    close_status, close_pnl = close_fact or ("FILLED_PNL_PENDING", None)
                self._mark_order(str(order["id"]), close_status, close_pnl)
                if order.get('manual_cancelled') or (order.get('buy_reentry_quote') or {}).get('noReentry'):
                    continue  # Explicit market disposal must not create another BUY.
                target_index = order["level_index"] + (1 if order["side"] == "Buy" else -1)
                self._place_cell(
                    client, dict(symbol, quantity_per_cell=order["quantity"]),
                    side="Sell" if order["side"] == "Buy" else "Buy",
                    level_index=target_index, price=levels[target_index], paired_order_id=str(order["id"]),
                )
            elif exchange_status in {"Cancelled", "Rejected", "Deactivated"}:
                if not self._queue_post_only_replacement(client, symbol, order):
                    self._mark_order(str(order["id"]), exchange_status.upper())
        self._refresh_cell_totals(str(symbol["run_id"]), str(symbol["symbol"]))

    def _queue_post_only_replacement(
        self, client: BybitClient, symbol: dict[str, Any], order: dict[str, Any],
    ) -> bool:
        """Preserve a zero-fill rejected attempt and journal one fresh retry.

        Cancellation alone is never retry authority. Bybit's exact PostOnly
        rejection, matching identities, and explicit zero fill are required.
        CAS + insertion share a transaction; crashes cannot orphan the retry.
        No exchange write is issued here. Waiting submission rechecks economics.
        """
        if (getattr(client, "exchange", "BYBIT") != "BYBIT"
                or order.get('extra_buy_batch_id')
                or order.get("post_only") is not True
                or order.get("role") not in {"CELL_BUY", "CELL_SELL"}
                or order.get("manual_cancelled")
                or order.get("status") not in ACTIVE_ORDER_STATUSES | {"CANCELLED", "REJECTED"}
                or not order.get("exchange_order_id")):
            return False
        rows = client.order_history(order["symbol"], order["order_link_id"]).get("list") or []
        exact = [row for row in rows
                 if str(row.get("orderId") or "") == str(order["exchange_order_id"])
                 and row.get("orderLinkId") == order["order_link_id"]
                 and row.get("symbol") == order["symbol"]
                 and row.get("side") == order["side"]]
        if len(exact) != 1:
            return False
        fact = exact[0]
        if (fact.get("orderStatus") not in {"Cancelled", "Rejected"}
                or fact.get("rejectReason") != "EC_PostOnlyWillTakeLiquidity"
                or fact.get("timeInForce") != "PostOnly"):
            return False
        try:
            if (number(fact.get("cumExecQty"), "filled quantity") != ZERO
                    or number(fact.get("cumExecValue"), "filled value") != ZERO
                    or number(fact.get("qty"), "order quantity") != order["quantity"]):
                return False
        except ValueError:
            return False
        replacement_id = str(uuid.uuid4())
        link = self._link(order["run_id"], order["symbol"], order["cycle_number"],
                          order["side"][0], order["level_index"])
        with self.database.connect() as connection:
            claimed = connection.execute(
                """UPDATE grid_orders o SET status = 'POST_ONLY_REPLACED', updated_at = now()
                   WHERE o.id = %s AND o.status = %s AND EXISTS (
                       SELECT 1 FROM grid_run_symbols s
                       WHERE s.run_id = o.run_id AND s.symbol = o.symbol
                         AND s.cycle_number = o.cycle_number AND s.status = 'RUNNING')
                   RETURNING o.id""", (order["id"], order["status"]),
            ).fetchone()
            if not claimed:
                return False
            connection.execute(
                """INSERT INTO grid_orders (
                       id, run_id, symbol, cycle_number, level_index, order_link_id,
                       role, side, order_type, price, quantity, status,
                       reduce_only, post_only, paired_order_id,
                       source_fill_quantity, cell_min_net_usdt, buy_reentry_quote)
                   SELECT %s, run_id, symbol, cycle_number, level_index, %s,
                          role, side, order_type, price, quantity, 'WAITING_POST_ONLY',
                          reduce_only, post_only, paired_order_id,
                          source_fill_quantity, cell_min_net_usdt, buy_reentry_quote
                   FROM grid_orders WHERE id = %s""",
                (replacement_id, link, order["id"]),
            )
        return True

    def _retry_waiting(self, client: BybitClient, symbol: dict[str, Any], order: dict[str, Any]) -> None:
        from .grid_position_build import opening_protection
        from .grid_sell_recovery import submission_allowed
        from .grid_pair_step import enabled as source_step_enabled
        if not submission_allowed(self, client, symbol, order):
            return
        order_price = Decimal(str(order["price"]))
        if order["side"] == "Sell":
            try:
                pricing_symbol = dict(symbol, quantity_per_cell=order["quantity"], _sell_ladder_order_id=order.get("id"))
                if order.get('cell_min_net_usdt') is not None:
                    pricing_symbol['min_net_profit_usdt'] = order['cell_min_net_usdt']
                order_price, may_submit = self._live_safe_sell_target(
                    client, pricing_symbol, order_price,
                    paired_order_id=order.get("paired_order_id"), level_index=order["level_index"],
                    **({'source_fill_quantity':order['source_fill_quantity']} if order.get('source_fill_quantity') is not None else {}),
                )
            except (BybitError, ValueError, TypeError) as exc:
                if hasattr(exc, 'target_price'):
                    with self.database.connect() as connection:
                        connection.execute('UPDATE grid_orders SET price=%s WHERE id=%s', (exc.target_price, order['id']))
                        connection.execute('UPDATE grid_run_symbols SET error_text=%s WHERE run_id=%s AND symbol=%s', (str(exc), symbol['run_id'],symbol['symbol']))
                return
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE grid_orders SET price = %s, updated_at = now() WHERE id = %s",
                    (order_price, order["id"]),
                )
            if not may_submit:
                return
        else:
            if self._buy_is_paused(symbol):
                self._mark_order(str(order["id"]), "BUY_PAUSED")
                return
            self._assert_new_live_exposure_enabled(symbol["run_id"])
        if order['side']=='Buy' and order.get('paired_order_id') and symbol.get('buy_reentry_enabled') and allowed(symbol, 'extra_buy'):
            from .grid_buy_reentry import prepare
            target=prepare(self,client,symbol,order)
            if target is None:
                return
            order_price=target
        # A missed SELL may join the fresh ask instead of waiting indefinitely
        # below the market. BUY levels retain their original price and bounds.
        try:
            book = client.orderbook(order["symbol"], limit=1)
            bid = number(book["b"][0][0], "best bid")
            ask = number(book["a"][0][0], "best ask")
            if not ZERO < bid < ask:
                return
            if (order["side"] == "Sell" and order_price <= bid
                    and symbol.get("sell_retarget_enabled") and not source_step_enabled(symbol)):
                instruments = client.instrument_info(order["symbol"]).get("list") or []
                instrument = next((row for row in instruments if row.get("symbol") == order["symbol"]), {})
                order_price, may_submit = _safe_sell_target(
                    symbol, ask, source_floor=order_price,
                    tick_size=(instrument.get("priceFilter") or {}).get("tickSize"),
                )
                # The final TP retains its independent price and ownership.
                if not may_submit:
                    return
                with self.database.connect() as connection:
                    connection.execute(
                        "UPDATE grid_orders SET price = %s, updated_at = now() WHERE id = %s",
                        (order_price, order["id"]),
                    )
            if ((order["side"] == "Sell" and order_price <= bid)
                    or (order["side"] == "Buy" and order_price >= ask)):
                if order["side"] == "Buy" and str((order.get('proof') or {}).get('waitingReason') or '').startswith('Aligning the grid'):
                    return  # The ladder repair owns this cell's reason (grid_ladder_repair).
                _waiting_reason(self.database, order["id"],
                    f"The market is below this BUY price (best ask {_text(ask)}): a PostOnly order would fill at once. Waiting for the price to rise above it."
                    if order["side"] == "Buy" else
                    f"The market is above this SELL price (best bid {_text(bid)}): a PostOnly order would fill at once. Waiting for the price to fall below it.")
                return
        except (BybitError, ValueError, KeyError, IndexError, AttributeError, TypeError):
            return
        if order['side']=='Buy':
            from .grid_long_budget import admit
            if not admit(self,client,symbol,order['id'],order_price,order['quantity']):
                return
        self._mark_order(str(order["id"]), "SUBMISSION_UNCERTAIN")
        reentry = order['side']=='Buy' and order.get('paired_order_id') and symbol.get('buy_reentry_enabled') and allowed(symbol, 'extra_buy')
        if reentry:
            from .grid_buy_reentry import state
            state(self.database,symbol,'UNCERTAIN','We check the confirmation of the repeated BUY; Re-sending is prohibited.')
        try:
            result = client.place_order(
                symbol=order["symbol"], side=order["side"], order_type="Limit",
                quantity=_text(order["quantity"]), price=_text(order_price),
                order_link_id=order["order_link_id"], time_in_force="PostOnly",
                reduce_only=order["reduce_only"],
                **opening_protection(symbol, order['side']),
            )
        except BybitError as exc:
            if getattr(exc, 'not_sent', False):
                self._mark_order(str(order['id']), 'WAITING_POST_ONLY')
                if reentry:
                    state(self.database,symbol,'WAITING','The request is deferred until the shared request budget is available.')
                return
            if exc.rejected:
                self._mark_order(str(order["id"]), "WAITING_POST_ONLY")
                if reentry:
                    state(self.database,symbol,'WAITING','The exchange rejected the repeated BUY; check the status before repeating.')
            rows = client.order_history(order["symbol"], order["order_link_id"]).get("list") or []
            existing = next((row for row in rows if row.get("orderLinkId") == order["order_link_id"]), None)
            if not existing:
                return
            result = {"orderId": existing.get("orderId")}
        if not result.get("orderId"):
            return
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_orders SET exchange_order_id = %s, status = 'SUBMITTED', updated_at = now() WHERE id = %s",
                (result.get("orderId"), order["id"]),
            )
        if reentry:
            state(self.database,symbol,'SUBMITTED','The freed BUY order was placed for a pullback near the current market.',price=str(order_price),quantity=str(order['quantity']))

    def _refresh_cell_totals(self, run_id: str, symbol: str) -> None:
        with self.database.connect() as connection:
            totals = connection.execute(
                """
                SELECT count(*) FILTER (
                           WHERE role = 'CELL_SELL'
                             AND status IN ('FILLED', 'FILLED_PNL_PENDING', 'FILLED_NET_UNCONFIRMED')
                       ) AS completed,
                       COALESCE(sum(closed_pnl_usdt) FILTER (WHERE role = 'CELL_SELL'), 0) AS profit
                FROM grid_orders
                WHERE run_id = %s AND symbol = %s
                  AND cycle_number = (
                      SELECT cycle_number FROM grid_run_symbols
                      WHERE run_id = %s AND symbol = %s
                  )
                """,
                (run_id, symbol, run_id, symbol),
            ).fetchone()
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET completed_cells = %s, grid_profit_usdt = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s
                """,
                (totals["completed"], totals["profit"], run_id, symbol),
            )
            connection.execute(
                """
                UPDATE grid_completed_cycles AS completed
                SET completed_cells = totals.completed,
                    grid_profit_usdt = totals.profit,
                    updated_at = now()
                FROM (
                    SELECT cycle_number,
                           count(*) FILTER (
                               WHERE role = 'CELL_SELL'
                                 AND status IN ('FILLED', 'FILLED_PNL_PENDING', 'FILLED_NET_UNCONFIRMED')
                           ) AS completed,
                           COALESCE(sum(closed_pnl_usdt) FILTER (
                               WHERE role = 'CELL_SELL'
                           ), 0) AS profit
                    FROM grid_orders
                    WHERE run_id = %s AND symbol = %s
                    GROUP BY cycle_number
                ) AS totals
                WHERE completed.run_id = %s AND completed.symbol = %s
                  AND completed.cycle_number = totals.cycle_number
                """,
                (run_id, symbol, run_id, symbol),
            )

    def _refresh_final_close_totals(
        self, run_id: str, symbol: str, cycle_number: int,
        fallback_order_id: str | None = None, *, allow_no_fills: bool = False,
    ) -> bool:
        """Finish only after exact fills; publish USDT NET only when confirmed."""
        with self.database.connect() as connection:
            totals = connection.execute(
                """
                SELECT count(*) FILTER (
                           WHERE closed_pnl_usdt IS NULL
                             AND status NOT IN (
                                 'CANCELLED', 'REJECTED', 'DEACTIVATED',
                                 'FILLED_NET_UNCONFIRMED'
                             )
                       ) AS pending,
                       count(closed_pnl_usdt) AS confirmed,
                       count(*) FILTER (
                           WHERE status = 'FILLED_NET_UNCONFIRMED'
                       ) AS net_unconfirmed,
                       COALESCE(sum(closed_pnl_usdt), 0) AS pnl,
                       (array_agg(exchange_order_id ORDER BY created_at DESC)
                           FILTER (WHERE closed_pnl_usdt IS NOT NULL
                               OR status = 'FILLED_NET_UNCONFIRMED'))[1]
                           AS filled_order_id
                FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role = 'FINAL_CLOSE'
                """,
                (run_id, symbol, cycle_number),
            ).fetchone()
            confirmed = int(totals["confirmed"] or 0)
            net_unconfirmed = int(totals["net_unconfirmed"] or 0)
            if int(totals["pending"] or 0) or (not confirmed + net_unconfirmed and not allow_no_fills):
                return False
            net_total = totals["pnl"] if not net_unconfirmed else None
            if allow_no_fills and not confirmed + net_unconfirmed:
                # A cancelled TP revision is not the cycle's executed close.
                for table in ("grid_run_symbols", "grid_completed_cycles"):
                    connection.execute(
                        f"UPDATE {table} SET final_close_order_id = NULL "
                        "WHERE run_id = %s AND symbol = %s AND cycle_number = %s",
                        (run_id, symbol, cycle_number),
                    )
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET final_close_order_id = COALESCE(final_close_order_id, %s),
                    final_close_pnl_usdt = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                """,
                (
                    totals.get("filled_order_id") or fallback_order_id,
                    net_total, run_id, symbol, cycle_number,
                ),
            )
            connection.execute(
                """
                UPDATE grid_completed_cycles
                SET final_close_order_id = COALESCE(final_close_order_id, %s),
                    final_close_pnl_usdt = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                """,
                (
                    totals.get("filled_order_id") or fallback_order_id,
                    net_total, run_id, symbol, cycle_number,
                ),
            )
        return True

    def _reconcile_liquidation(self, client, run: dict, symbol: dict, *, recover_kept: bool = False) -> bool:
        """Archive a proved liquidation without any exchange write/new entry."""
        if not callable(getattr(client, "liquidation_orders", None)):
            return False
        with self.database.connect() as connection:
            orders = connection.execute(
                "SELECT * FROM grid_orders WHERE run_id = %s AND symbol = %s AND cycle_number = %s ORDER BY created_at, id",
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
            ).fetchall()
        if not any(row.get("exchange_order_id") for row in orders):  # Demo and Live
            # a coin with no order ever sent to the exchange (SOL: blocked by the check before
            # entry) has nothing that could be liquidated; it must not hang in STOPPING forever.
            return False
        scope = Scope(getattr(client, "exchange", "BYBIT"), str(run["exchange_connection_id"]),
                      str(symbol["run_id"]), str(symbol["symbol"]), int(symbol["cycle_number"]))
        try:
            if recover_kept:
                if symbol.get('stopped_at') is None:
                    raise ValueError('The boundary of the completed cycle is not confirmed.')
                proof = confirmed_liquidation(scope, orders, client,
                    end_ms=int(symbol['stopped_at'].timestamp() * 1000))
            else:
                proof = confirmed_liquidation(scope, orders, client)
            if not proof:
                return False
            # Recheck immediately before the local transaction. Concurrent
            # manual exchange activity cannot be hidden under a terminal card.
            positions = client.position(symbol["symbol"]).get("list")
            if (not isinstance(positions, list)
                    or (not positions and scope.exchange != "BINANCE")
                    or any(row.get("symbol") != symbol["symbol"] or str(row.get("positionIdx")) != "0"
                           or _size(row) != ZERO for row in positions)
                    or client.open_orders_for_symbol(symbol["symbol"]).get("list") != []):
                raise ValueError("The exchange state changed during liquidation reconciliation.")
        except (ValueError, TypeError, KeyError) as exc:
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE grid_run_symbols SET error_text = %s, updated_at = now() WHERE run_id = %s AND symbol = %s AND cycle_number = %s",
                    (f"cycle closure awaits reconciliation; new entry not created: {exc}",
                     symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
                )
            return True
        final = proof["closures"][-1]["order"]
        closed_at = _exchange_datetime(final["updatedTime"])
        with self.database.connect() as connection:
            locked = connection.execute(
                "SELECT status, cycle_number, close_method FROM grid_run_symbols WHERE run_id = %s AND symbol = %s FOR UPDATE",
                (symbol["run_id"], symbol["symbol"]),
            ).fetchone()
            if not locked or locked["cycle_number"] != symbol["cycle_number"]:
                return True
            if locked["status"] in TERMINAL_SYMBOL_STATUSES and not (
                    recover_kept and locked['status'] == 'STOPPED'
                    and locked['close_method'] == 'KEEP_POSITION'):
                return True
            for closure in proof["closures"]:
                fact = closure["order"]
                stamp = _exchange_datetime(fact["updatedTime"])
                connection.execute(
                    """INSERT INTO grid_orders (id, run_id, symbol, cycle_number,
                        exchange_order_id, order_link_id, role, side, order_type,
                        price, quantity, status, reduce_only, post_only, closed_pnl_usdt,
                        created_at, updated_at)
                       VALUES (%s,%s,%s,%s,%s,%s,'FINAL_CLOSE','Sell',%s,%s,%s,%s,true,false,%s,%s,%s)
                       ON CONFLICT (order_link_id) DO NOTHING""",
                    (str(uuid.uuid4()), symbol["run_id"], symbol["symbol"], symbol["cycle_number"],
                     fact["orderId"], f"chliq-{fact['orderId']}", fact.get("orderType") or "Market", Decimal(fact["avgPrice"]),
                     Decimal(fact["cumExecQty"]), "FILLED" if closure["pnl"] is not None else "FILLED_PNL_PENDING",
                     closure["pnl"], stamp, stamp),
                )
            # These are local workflow deactivations, not invented exchange
            # Cancelled facts/PnL. Full execution history proves no fill and
            # fresh snapshots prove no outstanding order after liquidation.
            for order in orders:
                if (order["status"] in RECONCILABLE_ORDER_STATUSES
                        and not proof["quantities"].get(str(order.get("exchange_order_id")), ZERO)):
                    connection.execute(
                        "UPDATE grid_orders SET status = 'DEACTIVATED', updated_at = now() WHERE id = %s",
                        (order["id"],),
                    )
            connection.execute(
                """UPDATE grid_run_symbols SET status = 'STOPPED', close_method = 'LIQUIDATION',
                    stop_after_cycle = true, final_close_order_id = %s,
                    final_close_pnl_usdt = %s, stopped_at = %s, error_text = NULL, updated_at = now()
                   WHERE run_id = %s AND symbol = %s AND cycle_number = %s""",
                (final["orderId"], proof["final_pnl"], closed_at,
                 symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
            )
            self._archive_completed_cycle(symbol["run_id"], symbol["symbol"], connection=connection)
        return True

    def _archive_completed_cycle(self, run_id: Any, symbol: str, *, connection=None) -> None:
        """Persist one immutable cycle identity before the mutable row is reused."""
        with (self.database.connect() if connection is None else nullcontext(connection)) as connection:
            connection.execute(
                """
                INSERT INTO grid_completed_cycles (
                    run_id, symbol, cycle_number, status, completed_cells,
                    grid_profit_usdt, final_close_order_id, final_close_pnl_usdt,
                    close_method, started_at, stopped_at, updated_at,
                    plan_snapshot, levels_snapshot
                )
                SELECT current.run_id, current.symbol, current.cycle_number,
                       CASE WHEN current.close_method = 'LIQUIDATION' THEN 'LIQUIDATED' ELSE 'STOPPED' END,
                       count(orders.id) FILTER (
                           WHERE orders.role = 'CELL_SELL'
                             AND orders.status IN ('FILLED', 'FILLED_PNL_PENDING', 'FILLED_NET_UNCONFIRMED')
                       ),
                       COALESCE(sum(orders.closed_pnl_usdt) FILTER (
                           WHERE orders.role = 'CELL_SELL'
                       ), 0),
                       COALESCE(
                           current.final_close_order_id,
                           max(orders.exchange_order_id) FILTER (
                               WHERE orders.role = 'FINAL_CLOSE'
                                 AND orders.status IN ('FILLED', 'FILLED_PNL_PENDING', 'FILLED_NET_UNCONFIRMED')
                           )
                       ),
                       CASE
                           WHEN current.close_method = 'LIQUIDATION'
                               THEN current.final_close_pnl_usdt
                           WHEN count(orders.id) FILTER (
                               WHERE orders.role = 'FINAL_CLOSE'
                                 AND orders.status = 'FILLED_NET_UNCONFIRMED'
                           ) > 0 THEN NULL
                           WHEN current.close_method = 'GRID_CELLS'
                               THEN COALESCE(current.final_close_pnl_usdt, 0)
                           ELSE COALESCE(
                               current.final_close_pnl_usdt,
                               sum(orders.closed_pnl_usdt) FILTER (
                                   WHERE orders.role = 'FINAL_CLOSE'
                               )
                           )
                       END,
                       current.close_method,
                       current.started_at,
                       COALESCE(current.stopped_at, now()), now(),
                       to_jsonb(current),
                       (SELECT jsonb_agg(jsonb_build_object('level_index', level_index, 'price', price)
                                         ORDER BY level_index)
                        FROM grid_levels WHERE run_id = current.run_id AND symbol = current.symbol)
                FROM grid_run_symbols AS current
                LEFT JOIN grid_orders AS orders
                  ON orders.run_id = current.run_id
                 AND orders.symbol = current.symbol
                 AND orders.cycle_number = current.cycle_number
                WHERE current.run_id = %s AND current.symbol = %s
                GROUP BY current.run_id, current.symbol, current.cycle_number,
                         current.final_close_order_id, current.final_close_pnl_usdt,
                         current.close_method, current.started_at, current.stopped_at
                ON CONFLICT (run_id, symbol, cycle_number) DO UPDATE SET
                    status = EXCLUDED.status,
                    completed_cells = EXCLUDED.completed_cells,
                    grid_profit_usdt = EXCLUDED.grid_profit_usdt,
                    final_close_order_id = COALESCE(
                        EXCLUDED.final_close_order_id,
                        grid_completed_cycles.final_close_order_id
                    ),
                    final_close_pnl_usdt = COALESCE(
                        EXCLUDED.final_close_pnl_usdt,
                        grid_completed_cycles.final_close_pnl_usdt
                    ),
                    close_method = COALESCE(
                        EXCLUDED.close_method, grid_completed_cycles.close_method
                    ),
                    plan_snapshot = COALESCE(
                        grid_completed_cycles.plan_snapshot, EXCLUDED.plan_snapshot
                    ),
                    levels_snapshot = COALESCE(
                        grid_completed_cycles.levels_snapshot, EXCLUDED.levels_snapshot
                    ),
                    stopped_at = LEAST(
                        EXCLUDED.stopped_at, grid_completed_cycles.stopped_at
                    ),
                    updated_at = now()
                """,
                (run_id, symbol),
            )

    def _resolve_terminal_final_closes(self, client, symbol) -> tuple[bool, bool]:
        """Prove every obsolete final TP either has exact close facts or no fill."""
        with self.database.connect() as connection:
            orders = connection.execute(
                "SELECT * FROM grid_orders WHERE run_id = %s AND symbol = %s "
                "AND cycle_number = %s AND role = 'FINAL_CLOSE'",
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
            ).fetchall()
        facts = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
        has_fills = False
        for order in orders:
            exchange_id = str(order.get("exchange_order_id") or "")
            exact = next((row for row in facts if exchange_id
                          and str(row.get("orderId") or "") == exchange_id), None)
            if exact:
                status, pnl = _close_fact_state(exact)
                self._mark_order(str(order["id"]), status, pnl)
                has_fills = True
                continue
            if order["status"] == "REJECTED" and not exchange_id:
                continue  # Submission was rejected before an exchange order existed.
            rows = client.order_history(symbol["symbol"], order["order_link_id"]).get("list") or []
            history = next((row for row in rows
                            if (exchange_id and str(row.get("orderId") or "") == exchange_id)
                            or row.get("orderLinkId") == order["order_link_id"]), None)
            if (not history or history.get("orderStatus") not in
                    {"Cancelled", "Rejected", "Deactivated"}
                    or history.get("cumExecQty") is None
                    or Decimal(str(history["cumExecQty"])) != ZERO):
                return False, has_fills
            self._mark_order(str(order["id"]), str(history["orderStatus"]).upper())
        return True, has_fills

    def _finalize_symbol(self, client: BybitClient, run: dict[str, Any], symbol: dict[str, Any], *, restart: bool) -> None:
        # Both manual stops and restarts must resolve replaced maker TPs
        # before requiring the exact aggregate.  This only reads exchange
        # facts; it neither creates opposite cells nor changes live orders.
        if restart:
            # Stop flat-cycle BUYs before waiting for historical PnL publication.
            self._cancel_and_confirm_flat(client, symbol)
            positions = client.position(symbol["symbol"]).get("list")
            if isinstance(positions, list) and any(_size(row) != ZERO for row in positions):
                if symbol.get("close_method") == "GRID_CELLS":
                    with self.database.connect() as connection:
                        connection.execute(
                            "UPDATE grid_run_symbols SET status = 'RUNNING', updated_at = now() "
                            "WHERE run_id = %s AND symbol = %s AND status = 'RESTARTING'",
                            (symbol["run_id"], symbol["symbol"]),
                        )
                raise BybitError("BUY filled during cancellation: the position remains monitored; no new cycle was created.")
            if not isinstance(positions, list):
                raise BybitError("The position changed when orders were canceled; completion of the cycle awaits reconciliation.")
        self._sync_symbol_orders(client, symbol)
        final = self._latest_order(symbol, "FINAL_CLOSE")
        if final and final.get("status") in {"CANCELLED", "REJECTED", "DEACTIVATED"}:
            ready, has_fills = self._resolve_terminal_final_closes(client, symbol)
            owned_flat_guard = (symbol.get("close_method") == "GRID_DOWNSIDE_PROTECTION"
                                and (symbol.get("downside_protection_state") or {}).get("status") == "FLAT_CONFIRMED")
            if not has_fills and symbol.get("close_method") != "GRID_CELLS" and not owned_flat_guard:
                return  # Flatness alone never proves an external/manual close's PnL.
            if not ready or not self._refresh_final_close_totals(
                str(symbol["run_id"]), str(symbol["symbol"]),
                int(symbol["cycle_number"]), allow_no_fills=not has_fills,
            ):
                return
            final = None
        if final:
            close_order_id = str(final.get("exchange_order_id") or "")
            facts = client.closed_pnl_for_symbol(symbol["symbol"]).get("list") or []
            exact = next(
                (row for row in facts if str(row.get("orderId") or "") == close_order_id),
                None,
            )
            if exact:
                order_status, close_pnl = _close_fact_state(exact)
                self._mark_order(str(final["id"]), order_status, close_pnl)
                self._reconcile_aged_out_cancelled_final_orders(
                    client, symbol, final, facts,
                )
            else:
                if self._exchange_status(client, final) == "Filled":
                    self._mark_order(str(final["id"]), "FILLED_PNL_PENDING")
                return
            if not self._refresh_final_close_totals(
                str(symbol["run_id"]), str(symbol["symbol"]),
                int(symbol["cycle_number"]), close_order_id,
            ):
                return
        # Rows that never reached the exchange (waiting for Post-Only / paused BUY) belong to the
        # cycle that just ended; leave none behind as "waiting".
        self._retire_unsent_orders(symbol)
        if restart:
            self._restart_after_take_profit(run, symbol)
            return
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = 'STOPPED',
                    stopped_at = now(), updated_at = now()
                WHERE run_id = %s AND symbol = %s
                """,
                (symbol["run_id"], symbol["symbol"]),
            )

    def _retire_unsent_orders(self, symbol: dict[str, Any]) -> None:
        """Mark never-sent waiting rows of the finished cycle CANCELLED (no exchange order exists for them)."""
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_orders SET status = 'CANCELLED', updated_at = now()
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND status IN ('WAITING_POST_ONLY', 'BUY_PAUSED')
                  AND COALESCE(exchange_order_id, '') = ''
                """,
                (symbol["run_id"], symbol["symbol"], symbol["cycle_number"]),
            )

    def _stop_before_new_entry_if_requested(self, run_id: Any, symbol: str) -> bool:
        """Stop a prepared cycle before it can create fresh exchange exposure."""
        with self.database.connect() as connection:
            row = connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = 'STOPPED',
                    close_method = COALESCE(close_method, 'STOP_AFTER_CYCLE'),
                    cycle_number = CASE
                        WHEN restart_count > 0 THEN cycle_number - 1
                        ELSE cycle_number
                    END,
                    restart_count = GREATEST(restart_count - 1, 0),
                    stopped_at = COALESCE(stopped_at, now()), updated_at = now(),
                    error_text = NULL
                WHERE run_id = %s AND symbol = %s
                  AND status = 'STARTING'
                  AND ((buy_paused = true AND buy_pause_origin <> 'PROTECTION') OR stop_after_cycle = true OR (cycle_limit IS NOT NULL
                       AND cycle_number - cycle_start_number + 1 > cycle_limit))
                RETURNING symbol
                """,
                (run_id, symbol),
            ).fetchone()
        return row is not None

    def _finish_without_next_cycle_if_requested(self, run_id: Any, symbol: str) -> bool:
        """Finish a flat completed cycle instead of calculating another entry."""
        with self.database.connect() as connection:
            row = connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = 'STOPPED', stopped_at = COALESCE(stopped_at, now()),
                    updated_at = now(), error_text = NULL
                WHERE run_id = %s AND symbol = %s
                  AND ((buy_paused = true AND buy_pause_origin <> 'PROTECTION') OR stop_after_cycle = true OR (cycle_limit IS NOT NULL
                       AND cycle_number - cycle_start_number + 1 >= cycle_limit))
                  AND status IN ('RUNNING', 'RESTARTING')
                RETURNING symbol
                """,
                (run_id, symbol),
            ).fetchone()
        return row is not None

    def _restart_after_take_profit(self, run: dict[str, Any], symbol: dict[str, Any]) -> None:
        self._archive_completed_cycle(symbol["run_id"], symbol["symbol"])
        if symbol.get('buy_pause_origin') == 'STREAK':
            from .grid_buy_streak import finish_cycle
            finish_cycle(self,symbol)

        if self._finish_without_next_cycle_if_requested(
            symbol["run_id"], symbol["symbol"],
        ):
            return
        if (
            str(run["trading_mode"]) == "LIVE"
            and not bool(run.get("live_trading_enabled", False))
        ):
            with self.database.connect() as connection:
                connection.execute(
                    """
                    UPDATE grid_run_symbols
                    SET status = 'STOPPED', close_method = 'LIVE_DISABLED',
                        stopped_at = now(), updated_at = now(),
                        error_text = 'LIVE disabled: no automatic re-entry created.'
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (symbol["run_id"], symbol["symbol"]),
                )
            return
        user_id = str(run["user_id"])
        service = MultiGridService(
            ProfileRepository(self.database), GridRepository(self.database),
            self.security, self.config.exchange,
        )
        try:
            saved = symbol.get("config_override") or service.config(user_id, str(run["exchange_connection_id"]))
            from .grid_position_build import settings as build_settings
            saved = {**saved, **build_settings(symbol)}
            # Saved pre-retirement overrides are historical input, never a new
            # authorization to restart the removed source-only policy.
            config = MultiGridConfigRequest.model_validate({**saved, "symbols": [
                {**row, "sellStrategy": "SOURCE_PAIRS_V1" if row.get("sellStrategy") == "SOURCE_PAIRS_V1" else "POSITION_AVERAGE"}
                for row in saved["symbols"]
            ]})
            geometry = symbol.get("geometry_parameters")
            if geometry:
                config = MultiGridConfigRequest.model_validate({
                    **config.model_dump(mode="json", by_alias=True), **geometry,
                })
            if geometry:
                config._tp_cell_included = geometry.get("tpCellIncluded", False)
                config._tp_reference_policy = geometry.get("tpReferencePolicy", "LEGACY")
            config._reserve_allocation_policy = (geometry or {}).get("reserveAllocationPolicy", "UPFRONT_FULL_RESERVE_V1")
            config._initial_close_policy = (geometry or {}).get("initialClosePolicy", "LEGACY")
            config._pair_close_policy = (geometry or {}).get("pairClosePolicy", "LEGACY")
            config._budget_allocation_policy = symbol.get("budget_allocation_policy", "LEGACY")
            config = config.model_copy(update={"symbols": [
                row.model_copy(update={"sell_strategy": "SOURCE_PAIRS_V1" if symbol.get("sell_strategy") == "SOURCE_PAIRS_V1" else "POSITION_AVERAGE", "entry_price": None})
                if row.symbol.strip().upper() == str(symbol["symbol"]) else row
                for row in config.symbols
            ]})
            quote = service.calculate_new_exposure(
                user_id, config, {str(symbol["symbol"])},
                exchange_connection_id=str(run["exchange_connection_id"]),
            )
        except (ValueError, ExchangeConnectionError) as exc:
            self._wait_for_restart_calculation(
                symbol["run_id"], symbol["symbol"], str(exc),
            )
            return
        plan = next((item for item in quote["plans"] if item["symbol"] == symbol["symbol"]), None)
        if not plan or not plan["normal"]:
            blockers = [str(message) for message in (plan or {}).get("blockers") or []]
            self._wait_for_restart_calculation(
                symbol["run_id"], symbol["symbol"],
                "; ".join(blockers) or "No calculation was received for this coin.",
            )
            return
        with self.database.connect() as connection:
            connection.execute(
                "DELETE FROM grid_levels WHERE run_id = %s AND symbol = %s",
                (symbol["run_id"], symbol["symbol"]),
            )
            connection.execute(
                """
                UPDATE grid_run_symbols SET
                    restoration_state = NULL, entry_price = NULL, buy_trailing_state = NULL, buy_trailing_floor = NULL, status = 'STARTING', average_sell_reprice_enabled = true, average_sell_basis_enabled = false, adaptive_ladder_enabled = false, buy_reentry_enabled = false, buy_reentry_state = NULL, sell_reseed_state = NULL, budget_margin_enabled = true, budget_margin_rebalance_enabled = true, sell_retarget_enabled = true, partial_buy_sells_enabled = true, cycle_number = cycle_number + 1,
                    center_price = %s, lower_price = %s, upper_price = %s, step_pct = %s,
                    quantity_per_cell = %s, initial_market_quantity = %s,
                    initial_tp_reserve_quantity = %s, take_profit_price = %s, stop_loss_price = %s,
                    planned_stop_loss_risk_usdt = %s, restart_count = restart_count + 1,
                    grid_count = %s, geometry_parameters = %s,
                    range_mode = %s, requested_range_pct = %s,
                    take_profit_buffer_pct = %s, stop_loss_pct = %s, tick_size = %s,
                    final_close_order_id = NULL, final_close_pnl_usdt = NULL,
                    close_method = NULL, stopped_at = NULL, auto_margin_state = NULL, auto_margin_revision = auto_margin_revision + 1, downside_protection_state = NULL,
                    downside_protection_revision = downside_protection_revision + 1, grid_shift_state = NULL,
                    completed_cells = 0, grid_profit_usdt = 0,
                    updated_at = now(), error_text = NULL
                WHERE run_id = %s AND symbol = %s
                """,
                (
                    plan["centerPrice"], plan["lowerPrice"], plan["upperPrice"], plan["stepPct"],
                    plan["qtyPerCell"], plan["initialMarketQty"], plan.get("initialTpReserveQty", "0"), plan["takeProfitPrice"],
                    plan.get("stopLossPrice"), plan.get("plannedStopLossRiskUsdt"),
                    plan["gridCount"], Jsonb(plan["geometryParameters"]) if plan.get("geometryParameters") else None,
                    plan["rangeMode"], plan.get("requestedRangePct"),
                    plan["takeProfitBufferPct"], plan.get("stopLossPct"),
                    plan["instrument"]["tickSize"],
                    symbol["run_id"], symbol["symbol"],
                ),
            )
            connection.execute("UPDATE grid_run_symbols SET budget_allocation_policy=%s WHERE run_id=%s AND symbol=%s",
                               (plan.get("budgetAllocation", "LEGACY"), symbol["run_id"], symbol["symbol"]))
            apply_flexible_policy(connection, symbol["run_id"], symbol["symbol"])
            for index, price in enumerate(plan["prices"]):
                connection.execute(
                    "INSERT INTO grid_levels (run_id, symbol, level_index, price) VALUES (%s, %s, %s, %s)",
                    (symbol["run_id"], symbol["symbol"], index, price),
                )
        # STARTING is deliberately persisted before entry.  The next monitor
        # pass rechecks position/order ownership and submits exactly one entry;
        # a transient Bybit failure therefore retries without another cycle
        # increment or stale geometry rewrite.

    def _wait_for_restart_calculation(
        self, run_id: Any, symbol: str, reason: str,
    ) -> None:
        message = f"A new cycle awaits a fresh calculation: {reason}"
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = 'RESTARTING', error_text = %s, updated_at = now()
                WHERE run_id = %s AND symbol = %s AND status = 'RESTARTING'
                """,
                (message[:2000], run_id, symbol),
            )

    def _demo_run(self, run_id: Any) -> bool:
        with self.database.connect() as connection:
            row = connection.execute("SELECT trading_mode FROM grid_runs WHERE id = %s", (run_id,)).fetchone()
        return bool(row) and row['trading_mode'] in ('DEMO', 'LIVE')  # Live as well

    def _symbol_wait(self, symbol: dict[str, Any], message: str) -> None:
        # Visible, non-terminal wait; kept for this pass and cleared by the next clean one.
        waits = getattr(self, '_long_waits', set())
        self._long_waits = waits
        waits.add((str(symbol['run_id']), symbol['symbol']))
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_run_symbols SET error_text = %s, updated_at = now() WHERE run_id = %s AND symbol = %s",
                (message[:2000], symbol['run_id'], symbol['symbol']),
            )

    def _symbol_error(self, run_id: str, symbol: str, message: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE grid_run_symbols
                SET status = 'ERROR', error_text = %s, stopped_at = now(), updated_at = now()
                WHERE run_id = %s AND symbol = %s
                """,
                (message[:2000], run_id, symbol),
            )

    def _update_risk_after_protection(self, run_id: str, symbol: str, stop: Decimal) -> None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s",
                (run_id, symbol),
            ).fetchone()
            levels = connection.execute(
                "SELECT price FROM grid_levels WHERE run_id = %s AND symbol = %s ORDER BY level_index",
                (run_id, symbol),
            ).fetchall()
            half = buy_count(row)
            quantity = Decimal(str(row["quantity_per_cell"]))
            initial_quantity = Decimal(str(row["initial_market_quantity"]))
            center = Decimal(str(row["center_price"]))
            maker = Decimal(str(row["maker_fee_rate"]))
            taker = Decimal(str(row["taker_fee_rate"]))
            lower = [Decimal(str(item["price"])) for item in levels[:half]]
            entry_value = center * initial_quantity + sum((price * quantity for price in lower), ZERO)
            entry_fees = center * initial_quantity * taker + sum((price * quantity * maker for price in lower), ZERO)
            maximum_quantity = initial_quantity + quantity * Decimal(half)
            exit_value = maximum_quantity * stop
            net = exit_value - entry_value - entry_fees - exit_value * taker
            risk = max(ZERO, -net)
            connection.execute(
                "UPDATE grid_run_symbols SET stop_loss_price = %s, planned_stop_loss_risk_usdt = %s, updated_at = now() WHERE run_id = %s AND symbol = %s",
                (stop, risk, run_id, symbol),
            )
            total = connection.execute(
                "SELECT COALESCE(sum(planned_stop_loss_risk_usdt), 0) AS risk FROM grid_run_symbols WHERE run_id = %s",
                (run_id,),
            ).fetchone()["risk"]
            connection.execute(
                "UPDATE grid_runs SET session_risk_usdt = GREATEST(session_risk_usdt, %s), updated_at = now() WHERE id = %s",
                (total, run_id),
            )

    def _finish_run_if_terminal(self, run_id: str) -> None:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT count(*) AS total,
                       count(*) FILTER (WHERE status IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')) AS terminal,
                       count(*) FILTER (WHERE status = 'ERROR') AS errors
                FROM grid_run_symbols WHERE run_id = %s
                """,
                (run_id,),
            ).fetchone()
            if int(row["total"] or 0) and int(row["total"]) == int(row["terminal"]):
                connection.execute(
                    """
                    UPDATE grid_runs SET status = %s, stopped_at = now(), updated_at = now()
                    WHERE id = %s
                    """,
                    ("ERROR" if int(row["errors"] or 0) == int(row["total"]) else "STOPPED", run_id),
                )
