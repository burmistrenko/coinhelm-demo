"""Exact executed quantity of owned BUY orders during an ordinary Demo STOP.

Scope: ordinary per-symbol Grid
rows (``grid_run_symbols``) that the caller passes as ``STOPPING`` with close
method ``STOP_SYMBOL``.  Only the owned BUY cumulative fill journal is covered;
SELL / final-close executed quantity, fees, history accounting and signed or
Calculator flows are NOT implemented here.

Gate (:meth:`StopFillJournal.open`):
- caller row not ``STOPPING``/``STOP_SYMBOL``: ``None``, no query at all;
- current run is explicitly ``LIVE``: ``None`` (original Live path unchanged);
- current run is ``DEMO`` and the context is verified (same symbol row still
  ``STOPPING``/``STOP_SYMBOL``, same cycle and generation, Binance/Bybit, the
  client names the same exchange, the run has a non-empty owner ``user_id``
  and ``exchange_connection_id`` that match the caller row when it carries
  them): a journal is returned;
- anything else (row/run missing, unknown mode, changed lifecycle/cycle/
  generation, unsupported exchange, missing/mismatched client exchange,
  missing/mismatched owner or exchange account): :class:`StopFillFactsBlocked`.

Owner and account are captured at open() — before any native read — and are
bound into the write and the idempotent verify predicates, so a run whose
owner or account changed during the history read is never journaled.  This
is a journal scope guard only; account settings are neither read nor changed.

A closed-PnL record that names an owned BUY is contradictory in this scope and
blocks the pass (:meth:`StopFillJournal.reject_buy_close_facts`) instead of
marking the BUY filled from its planned quantity.

Bookkeeping only:
- reads normalized native order history that the caller already requested
  (or, for already-terminal local rows, the same read-only history endpoint);
- writes only ``grid_orders.executed_quantity`` of the exact owned BUY row,
  bound to the captured run/symbol/exchange/mode/cycle/generation and to the
  original order ID, link ID and requested quantity;
- never places, cancels or amends exchange orders, never touches planned
  quantity/price/cycle/protection and never invents a value.

Missing, ambiguous, malformed or contradictory facts raise
:class:`StopFillFactsBlocked` (a ``BybitError``) so the worker keeps the
symbol in ``STOPPING`` and retries on the next pass instead of completing the
STOP with an unknown fill.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from .exchange.bybit import BybitError

SUPPORTED_EXCHANGES = frozenset({"BINANCE", "BYBIT"})
NATIVE_TERMINAL = frozenset({"Filled", "Cancelled", "Rejected", "Deactivated", "PartiallyFilledCanceled"})
# Local terminal rows that may be rechecked, and the native statuses that agree with them.
PRIOR_LOCAL_COMPATIBLE = {"CANCELLED": frozenset({"Cancelled", "PartiallyFilledCanceled"})}

_SCOPE_QUERY = """
    /* stop-fill-scope */
    SELECT r.id AS run_id, r.trading_mode, r.exchange,
           r.user_id, r.exchange_connection_id,
           s.run_id AS symbol_run_id, s.symbol, s.status, s.close_method,
           s.cycle_number, s.cycle_generation
    FROM grid_runs r
    LEFT JOIN grid_run_symbols s ON s.run_id = r.id AND s.symbol = %s
    WHERE r.id = %s
"""

# Shared binding of every journal statement to the context captured at open().
_CONTEXT_PREDICATE = """
      o.id = %s AND o.run_id = %s AND o.symbol = %s AND o.side = 'Buy'
      AND o.cycle_number = %s
      AND o.exchange_order_id = %s AND o.order_link_id = %s AND o.quantity = %s
      AND s.run_id = o.run_id AND s.symbol = o.symbol
      AND s.status = 'STOPPING' AND s.close_method = 'STOP_SYMBOL'
      AND s.cycle_number = %s AND s.cycle_generation IS NOT DISTINCT FROM %s
      AND r.id = s.run_id AND r.trading_mode = 'DEMO' AND r.exchange = %s
      AND r.user_id = %s AND r.exchange_connection_id = %s
"""


class StopFillFactsBlocked(BybitError):
    """STOP completion waits: the exact executed BUY quantity is not confirmed."""


def _blocked(reason: str) -> StopFillFactsBlocked:
    return StopFillFactsBlocked(f"STOP: {reason}; completion is awaiting reconciliation.")


def _quantity(value: Any, label: str) -> Decimal:
    if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
        raise _blocked(f"{label} is not confirmed by the exchange")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise _blocked(f"{label} is invalid") from None
    if not parsed.is_finite() or parsed < 0:
        raise _blocked(f"{label} is invalid")
    return parsed


def _identity(value: Any) -> str:
    """Normalized owner/account identity; empty string means not confirmed."""
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def is_candidate(order: dict[str, Any], scope: dict[str, Any]) -> bool:
    """Owned BUY of the stopped cycle that actually reached the exchange."""
    return (
        order.get("side") == "Buy"
        and str(order.get("run_id")) == str(scope["run_id"])
        and order.get("symbol") == scope["symbol"]
        and order.get("cycle_number") == scope["cycle_number"]
        and bool(str(order.get("exchange_order_id") or "").strip())
    )


def confirmed_buy_fill(order: dict[str, Any], history: list[dict[str, Any]]) -> tuple[str, Decimal]:
    """Return ``(native_status, cumulative_executed_quantity)`` of one owned BUY.

    The native row must be the single history entry that names this order by
    exchange ID or link ID, and it must carry both IDs, the symbol and side.
    """
    exchange_id = str(order.get("exchange_order_id") or "")
    link_id = str(order.get("order_link_id") or "")
    if not exchange_id or not link_id:
        raise _blocked("BUY has no complete exchange identifier")
    related = [
        row for row in history
        if isinstance(row, dict)
        and (str(row.get("orderId") or "") == exchange_id or str(row.get("orderLinkId") or "") == link_id)
    ]
    if not related:
        raise _blocked("BUY history was not found on the exchange")
    if len(related) != 1:
        raise _blocked("BUY history is ambiguous")
    fact = related[0]
    if str(fact.get("orderId") or "") != exchange_id or str(fact.get("orderLinkId") or "") != link_id:
        raise _blocked("BUY ID/link do not match the journal")
    if fact.get("symbol") != order.get("symbol") or fact.get("side") != "Buy":
        raise _blocked("BUY symbol or side does not match the journal")
    status = str(fact.get("orderStatus") or "")
    if status not in NATIVE_TERMINAL:
        raise _blocked("BUY is not yet completed on the exchange")
    requested = _quantity(order.get("quantity"), "requested BUY quantity")
    if _quantity(fact.get("qty"), "BUY quantity on the exchange") != requested:
        raise _blocked("BUY quantity on the exchange does not match the journal")
    executed = _quantity(fact.get("cumExecQty"), "filled BUY quantity")
    if executed > requested:
        raise _blocked("filled BUY quantity exceeds the requested quantity")
    if status == "Filled" and executed != requested:
        raise _blocked("Filled status does not match the filled quantity")
    if status in {"Cancelled", "PartiallyFilledCanceled", "Deactivated"} and executed == requested:
        raise _blocked("cancellation of a fully filled BUY is contradictory")
    if status == "PartiallyFilledCanceled" and executed == 0:
        raise _blocked("partial cancellation of a BUY without a fill is contradictory")
    if status == "Rejected" and executed != 0:
        raise _blocked("a rejected BUY with a fill is contradictory")
    prior = order.get("executed_quantity")
    if prior is not None and executed < _quantity(prior, "previously confirmed BUY quantity"):
        raise _blocked("filled BUY quantity decreased")
    return status, executed


class StopFillJournal:
    """Per-call journal writer, created only inside the verified Demo STOP scope."""

    def __init__(self, database: Any, client: Any, scope: dict[str, Any]) -> None:
        self.database = database
        self.client = client
        self.scope = scope
        self.observed: set[str] = set()

    @classmethod
    def open(cls, database: Any, client: Any, symbol: dict[str, Any]) -> "StopFillJournal | None":
        # Cheap prefilter on the caller's row: other lifecycles never query anything new.
        if symbol.get("status") != "STOPPING" or symbol.get("close_method") != "STOP_SYMBOL":
            return None
        with database.connect() as connection:
            current = connection.execute(_SCOPE_QUERY, (symbol["symbol"], symbol["run_id"])).fetchone()
        mode = (current or {}).get("trading_mode")
        if mode == "LIVE":
            return None  # Explicit Live: original path, no new behaviour.
        if mode != "DEMO":
            # Run missing or mode unknown: cannot prove this is not a Demo candidate.
            raise _blocked("Grid launch mode is not confirmed")
        if current.get("symbol_run_id") is None or current.get("symbol") != symbol["symbol"]:
            raise _blocked("Grid symbol row was not found")
        if current.get("status") != "STOPPING" or current.get("close_method") != "STOP_SYMBOL":
            raise _blocked("symbol stop state has changed")
        if current.get("exchange") not in SUPPORTED_EXCHANGES:
            raise _blocked("the Grid exchange is not supported by BUY reconciliation")
        if current.get("cycle_number") is None or current.get("cycle_number") != symbol.get("cycle_number"):
            raise _blocked("Grid cycle has changed")
        if "cycle_generation" not in symbol or current.get("cycle_generation") != symbol.get("cycle_generation"):
            raise _blocked("Grid cycle generation has changed or is not confirmed")
        # Journal scope guard only: owner and exchange account are captured here,
        # before any native read, and bound into every later journal statement.
        for field, label in (("user_id", "Grid owner"), ("exchange_connection_id", "Grid exchange account")):
            if not _identity(current.get(field)):
                raise _blocked(f"{label} is not confirmed")
            if symbol.get(field) is not None and _identity(symbol.get(field)) != _identity(current.get(field)):
                raise _blocked(f"{label} has changed")
        client_exchange = getattr(client, "exchange", None)
        if not client_exchange or client_exchange != current["exchange"]:
            raise _blocked("exchange client does not match the Grid account")
        scope = {
            "run_id": current["run_id"], "symbol": current["symbol"], "trading_mode": "DEMO",
            "exchange": current["exchange"], "cycle_number": current["cycle_number"],
            "cycle_generation": current["cycle_generation"],
            "user_id": current["user_id"], "exchange_connection_id": current["exchange_connection_id"],
        }
        return cls(database, client, scope)

    def reject_buy_close_facts(self, orders: list[dict[str, Any]], closed_order_ids: set[str]) -> None:
        """A closed-PnL record naming an owned BUY is contradictory for this scope.

        Closed PnL is not a cumulative BUY fill fact: it must never stand in for
        missing native BUY history nor mark a BUY FILLED from its planned quantity.
        Checked for every owned BUY of this run/symbol (any cycle) before any
        status or journal write of the pass.  SELL/final-close rows are untouched.
        """
        for order in orders:
            exchange_id = str(order.get("exchange_order_id") or "").strip()
            if (
                exchange_id and exchange_id in closed_order_ids
                and order.get("side") == "Buy"
                and str(order.get("run_id")) == str(self.scope["run_id"])
                and order.get("symbol") == self.scope["symbol"]
            ):
                raise _blocked("closed PnL points to BUY instead of BUY execution history")

    def observe(self, order: dict[str, Any], history: list[dict[str, Any]]) -> str | None:
        """Validate and persist one reconcilable owned BUY before its status is marked.

        Returns the verified native terminal status for an owned BUY, else ``None``.
        """
        if not is_candidate(order, self.scope):
            return None
        status, executed = confirmed_buy_fill(order, history)
        self._persist(order, executed)
        self.observed.add(str(order["id"]))
        return status

    def recheck_prior_terminal(self) -> int:
        """Recheck current-cycle owned BUYs that were already CANCELLED before this pass.

        Includes rows with a previously journaled quantity: a later authoritative
        cumulative fill is recorded (monotonic), equal values are verified only.
        """
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                /* stop-fill-prior */
                SELECT * FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND side = 'Buy' AND status = ANY(%s)
                  AND COALESCE(exchange_order_id, '') <> ''
                ORDER BY created_at
                """,
                (self.scope["run_id"], self.scope["symbol"], self.scope["cycle_number"],
                 sorted(PRIOR_LOCAL_COMPATIBLE)),
            ).fetchall()
        written = 0
        for order in rows:
            if str(order["id"]) in self.observed or not is_candidate(order, self.scope):
                continue
            history = self.client.order_history(
                self.scope["symbol"], str(order.get("order_link_id") or ""),
            ).get("list") or []
            status, executed = confirmed_buy_fill(order, history)
            if status not in PRIOR_LOCAL_COMPATIBLE.get(str(order.get("status")), frozenset()):
                raise _blocked("BUY status in the journal contradicts the exchange")
            written += int(self._persist(order, executed))
            self.observed.add(str(order["id"]))
        return written

    def _bindings(self, order: dict[str, Any]) -> tuple[Any, ...]:
        return (
            order["id"], self.scope["run_id"], self.scope["symbol"], self.scope["cycle_number"],
            str(order["exchange_order_id"]), str(order["order_link_id"]),
            _quantity(order.get("quantity"), "requested BUY quantity"),
            self.scope["cycle_number"], self.scope["cycle_generation"], self.scope["exchange"],
            self.scope["user_id"], self.scope["exchange_connection_id"],
        )

    def _persist(self, order: dict[str, Any], executed: Decimal) -> bool:
        prior = order.get("executed_quantity")
        if prior is not None and _quantity(prior, "previously confirmed BUY quantity") == executed:
            # Idempotent value, but the captured context must still hold.
            with self.database.connect() as connection:
                current = connection.execute(
                    "/* stop-fill-verify */ SELECT o.executed_quantity FROM grid_orders AS o, "
                    "grid_run_symbols AS s, grid_runs AS r WHERE" + _CONTEXT_PREDICATE,
                    self._bindings(order),
                ).fetchone()
            if not current or current.get("executed_quantity") is None or Decimal(
                    str(current["executed_quantity"])) != executed:
                raise _blocked("BUY journal or stop context changed during reconciliation")
            return False
        with self.database.connect() as connection:
            changed = connection.execute(
                "/* stop-fill-write */ UPDATE grid_orders AS o SET executed_quantity = %s "
                "FROM grid_run_symbols AS s, grid_runs AS r WHERE" + _CONTEXT_PREDICATE
                + " AND (o.executed_quantity IS NULL OR o.executed_quantity <= %s) RETURNING o.id",
                (executed, *self._bindings(order), executed),
            ).fetchone()
        if not changed:
            raise _blocked("BUY journal or stop context changed during reconciliation")
        order["executed_quantity"] = executed
        return True
