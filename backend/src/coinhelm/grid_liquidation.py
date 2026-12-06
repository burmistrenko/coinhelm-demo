"""Read-only proof of an exchange liquidation belonging to one flat Grid cycle."""
from datetime import datetime, timezone
from decimal import Decimal

from .grid_ledger import Binding, LedgerError, Scope, integer, normalize_execution, number, rebuild


LIQUIDATION_TYPES = {"CreateByLiq", "CreateByTakeOver_PassThrough"}


def liquidation_candidates(rows, symbol, start_ms, *, exchange="BYBIT", closing_side="Sell"):
    """Liquidation enum, not negative PnL/flatness/a matching price, proves type."""
    unique = {}
    for row in rows:
        if exchange == "BINANCE":
            if row.get("liquidationType") != "LIQUIDATION":
                continue
            if row.get("positionSide") != "BOTH":
                raise LedgerError("Hedge liquidation is unsupported")
        elif row.get("createType") not in LIQUIDATION_TYPES:
            continue
        if (row.get("symbol") != symbol or row.get("side") != closing_side
                or row.get("orderStatus") != "Filled"
                or (exchange == "BYBIT" and row.get("reduceOnly") is not True)):
            raise LedgerError("Invalid liquidation order evidence")
        created = integer(row.get("createdTime"), "liquidation creation time")
        closed = integer(row.get("updatedTime"), "liquidation close time")
        if created < start_ms or closed < created:
            continue
        identity = str(row.get("orderId") or "")
        if not identity or number(row.get("cumExecQty"), "liquidation quantity") <= 0 or number(row.get("avgPrice"), "liquidation price") <= 0:
            raise LedgerError("Missing liquidation execution facts")
        if identity in unique and unique[identity] != row:
            raise LedgerError("Conflicting liquidation identity")
        unique[identity] = row
    return sorted(unique.values(), key=lambda row: (int(row["updatedTime"]), row["orderId"]))


def confirmed_liquidation(scope: Scope, orders: list, client, *, end_ms: int | None = None):
    """Return exact closure facts only after ownership/inventory conservation.

    No missing PnL is changed to zero. BustTrade is NOT normalized to ordinary
    Trade or given invented fees; closure financial values come from exact
    closed-PnL identities separately.
    """
    entry = [row for row in orders if row["role"] == "ENTRY" and row.get("exchange_order_id")]
    if len(entry) != 1:
        raise LedgerError("Liquidation requires exact initial ENTRY")
    entry = entry[0]
    history = client.order_history(scope.symbol, order_link_id=str(entry["order_link_id"])).get("list") or []
    exact = [row for row in history if str(row.get("orderId")) == str(entry["exchange_order_id"])
             and row.get("symbol") == scope.symbol and row.get("side") == "Buy" and row.get("orderStatus") == "Filled"]
    if len(exact) != 1:
        raise LedgerError("Initial ENTRY exchange identity is unconfirmed")
    start = integer(exact[0].get("createdTime"), "ENTRY creation time")
    liquidations = client.liquidation_orders(scope.symbol, start_ms=start)
    if liquidations.get("historyComplete") is not True:
        raise LedgerError("Liquidation order history is incomplete")
    candidates = liquidation_candidates(liquidations["list"], scope.symbol, start, exchange=scope.exchange)
    if end_ms is not None:
        if end_ms < start:
            raise LedgerError("Liquidation recovery interval is invalid")
        candidates = [row for row in candidates if int(row['updatedTime']) <= end_ms]
    if not candidates:
        return None
    # Once a liquidation is detected, an incomplete proof must not permit the
    # caller to enter the normal TP/next-entry branch.
    end = end_ms if end_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    snapshot = client.position(scope.symbol).get("list")
    if (not isinstance(snapshot, list) or (not snapshot and scope.exchange != "BINANCE")
            or any(row.get("symbol") != scope.symbol or str(row.get("positionIdx")) != "0" or number(row.get("size"), "position size") != 0 for row in snapshot)):
        raise LedgerError("Liquidation requires a fresh flat one-way position")
    if client.open_orders_for_symbol(scope.symbol).get("list") != []:
        raise LedgerError("Liquidation still has open orders; no new entry permitted")
    raw = client.execution_history_window(scope.symbol, start_ms=start, end_ms=end)
    if raw.get("historyComplete") is not True:
        raise LedgerError("Cycle executions are incomplete")
    local = {str(row["id"]): row for row in orders}
    liquidation_ids = {str(row["orderId"]) for row in candidates}
    bindings = []
    for row in orders:
        if not row.get("exchange_order_id") or str(row["exchange_order_id"]) in liquidation_ids:
            continue
        source = None
        if row["role"] == "CELL_SELL":
            parent = local.get(str(row.get("paired_order_id"))) if row.get("paired_order_id") else entry
            if not parent or parent["role"] not in {"ENTRY", "CELL_BUY"} or not parent.get("exchange_order_id"):
                raise LedgerError("Cell ownership is incomplete")
            source = str(parent["exchange_order_id"])
        bindings.append(Binding(scope, str(row["exchange_order_id"]), row["role"], source))
    executions = [normalize_execution(scope, row) for row in raw["list"]
                  if str(row.get("orderId") or "") not in liquidation_ids]
    ledger = rebuild(scope, executions, bindings, history_complete=True,
                     started_flat=True, one_way_confirmed=True)
    observed_entry = sum((item.quantity for item in {item.execution_id: item for item in executions}.values()
                          if item.order_id == str(entry["exchange_order_id"])), Decimal(0))
    if observed_entry != number(entry["quantity"], "ENTRY quantity"):
        raise LedgerError("Initial inventory is incomplete")
    quantity = sum((number(row["cumExecQty"], "liquidation quantity") for row in candidates), Decimal(0))
    if sum((lot.quantity for lot in ledger.lots), Decimal(0)) != quantity:
        raise LedgerError("Liquidation quantity does not reconcile to owned Grid inventory")
    # An ambiguous partial ordinary SELL cannot be silently published as a
    # full closed cell while recovering this terminal event.
    quantities = {}
    for item in {item.execution_id: item for item in executions}.values():
        quantities[item.order_id] = quantities.get(item.order_id, Decimal(0)) + item.quantity
    for row in orders:
        filled = quantities.get(str(row.get("exchange_order_id")), Decimal(0))
        if row["status"] in {"FILLED", "FILLED_PNL_PENDING", "FILLED_NET_UNCONFIRMED"} and str(row.get("exchange_order_id")) not in liquidation_ids and filled != number(row["quantity"], "filled order quantity"):
            raise LedgerError("Filled Grid order execution history is incomplete")
        if row["side"] == "Sell" and filled and filled != number(row["quantity"], "closing quantity"):
            raise LedgerError("Partial ordinary SELL needs explicit reconciliation")
    pnl_rows = client.closed_pnl_for_symbol(scope.symbol).get("list") or []
    facts = {}
    for row in pnl_rows:
        identity = str(row.get("orderId") or "")
        if identity in facts and facts[identity] != row:
            raise LedgerError("Conflicting closed-PnL identity")
        facts[identity] = row
    closures = []
    for row in candidates:
        fact = facts.get(str(row["orderId"]))
        pnl = None
        if fact:
            if fact.get("symbol") != scope.symbol or number(fact.get("qty"), "close fact quantity") != number(row["cumExecQty"], "liquidation quantity"):
                raise LedgerError("Liquidation PnL identity/quantity mismatch")
            if fact.get("closedPnl") not in (None, ""):
                pnl = number(fact["closedPnl"], "liquidation PnL")
        closures.append(dict(order=row, pnl=pnl))
    prior_final_pnls = [facts.get(str(row.get("exchange_order_id")), {}).get("closedPnl") for row in orders
                       if row["role"] == "FINAL_CLOSE" and str(row.get("exchange_order_id")) not in liquidation_ids
                       and quantities.get(str(row.get("exchange_order_id")), Decimal(0)) > 0]
    all_pnls = [closure["pnl"] for closure in closures] + prior_final_pnls
    return dict(closures=closures, quantities=quantities,
                final_pnl=sum((number(value, "final PnL") for value in all_pnls), Decimal(0))
                if all(value is not None for value in all_pnls) else None)
