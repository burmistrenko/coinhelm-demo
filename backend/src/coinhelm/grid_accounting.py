"""Application-facing execution collection for the canonical Grid ledger.

This is the normal cycle-report path, not a second strategy or shadow engine.
It has no order/position/configuration write operations.
"""
from datetime import datetime
from decimal import Decimal, localcontext

from .grid_ledger import VERSION, Binding, LedgerError, Scope, integer, normalize_execution, number, rebuild, _fees_usdt


def _time_ms(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise LedgerError("Cycle execution interval is unconfirmed")
    return int(value.timestamp() * 1000)


def collect_cycle_ledger(scope: Scope, report: dict, client, *, end_ms, final_id=None):
    """Exact owned executions of one LONG cycle -> the shared ledger. Read only.

    Shared by the completed-cycle accounting and the closed-trade pair reports, so
    there is one collection rule: the window starts at the exchange time of the
    cycle's own ENTRY, every execution must belong to the cycle, and a locally
    filled order must have its complete execution history. A final close is
    optional here (a running cycle has none).
    """
    orders = report["orders"]
    entry = [row for row in orders if row.get("role") == "ENTRY" and row.get("exchange_order_id")]
    if len(entry) != 1 or not str(entry[0].get("status") or "").startswith("FILLED"):
        raise LedgerError("Exact filled initial ENTRY required")
    # Local DB and exchange clocks can differ even for a pre-submit record.
    # Anchor to this exact exchange entry's creation time, never a padded local
    # interval or the mutable average/position of another cycle.
    entry_link = entry[0].get("order_link_id")
    if not entry_link:
        raise LedgerError("Initial ENTRY client identity is unconfirmed")
    entry_history = client.order_history(scope.symbol, order_link_id=str(entry_link)).get("list") or []
    exact_entry = [row for row in entry_history if str(row.get("orderId") or "") == str(entry[0]["exchange_order_id"])
                   and row.get("symbol") == scope.symbol and row.get("side") == "Buy"]
    if len(exact_entry) != 1:
        raise LedgerError("Exact exchange ENTRY time is unconfirmed")
    start = integer(exact_entry[0].get("createdTime"), "exchange ENTRY creation time")
    if end_ms < start:
        raise LedgerError("Invalid completed cycle interval")
    from .grid_inventory import bindings as inventory_bindings
    bindings = inventory_bindings(scope, orders, report.get('lifebuoys') or [])
    if final_id and str(final_id) not in {binding.order_id for binding in bindings}:
        # Exact cycle-owned recovered TP/SL ID, not a heuristic time/price match.
        bindings.append(Binding(scope, str(final_id), "FINAL_CLOSE"))
    history = client.execution_history_window(scope.symbol, start_ms=start, end_ms=end_ms)
    raw_by_id = {}
    for row in history["list"]:
        execution = normalize_execution(scope, row)
        if execution.execution_id in raw_by_id and raw_by_id[execution.execution_id] != row:
            raise LedgerError("Conflicting duplicate execution facts")
        raw_by_id[execution.execution_id] = row
    raw = list(raw_by_id.values())
    executions = [normalize_execution(scope, row) for row in raw]
    unique = {item.execution_id: item for item in executions}
    expected_entry = number(entry[0].get("quantity"), "initial quantity")
    observed_entry = sum((item.quantity for item in unique.values()
        if item.order_id == str(entry[0]["exchange_order_id"])), Decimal("0"))
    if expected_entry != observed_entry:
        raise LedgerError("Initial inventory history is incomplete")
    # Detect missing fills of a locally fully filled order, not just entry.
    for row in orders:
        if row.get("exchange_order_id") and str(row.get("status") or "").startswith("FILLED"):
            observed = sum((item.quantity for item in unique.values()
                if item.order_id == str(row["exchange_order_id"])), Decimal("0"))
            if observed != number(row.get("quantity"), "filled order quantity"):
                raise LedgerError("Filled order execution history is incomplete")
    if final_id and not any(item.order_id == str(final_id) and item.side == "SELL" for item in executions):
        raise LedgerError("Final close execution is missing")
    # Both supported workers reserve a flat one-way symbol before ENTRY.
    # Check fresh mode too; Hedge inputs are never treated as one-way lots.
    if scope.exchange == "BINANCE":
        client.account_info()  # Adapter independently rejects Hedge/Multi-Asset.
        one_way = all(row.get("positionSide") == "BOTH" for row in raw)
    else:
        positions = client.position(scope.symbol).get("list")
        one_way = isinstance(positions, list) and bool(positions) and all(
            str(row.get("positionIdx")) == "0" for row in positions)
    ledger = rebuild(scope, executions, bindings, history_complete=history.get("historyComplete"),
        started_flat=True, one_way_confirmed=one_way)
    return ledger, executions, raw, start


def completed_cycle_accounting(scope: Scope, report: dict, client) -> dict:
    """Owned report → complete execution window → one shared accounting engine.

    Existing exchange PnL remains separate. No current position is used as the
    archived cycle's position, and unknown funding never becomes zero.
    """
    cycle = report["cycle"]
    final_id = cycle.get("final_close_order_id")
    if not final_id:
        raise LedgerError("Final close identity is unconfirmed")
    ledger, executions, raw, start = collect_cycle_ledger(
        scope, report, client, end_ms=_time_ms(cycle.get("stopped_at")), final_id=final_id)
    end = _time_ms(cycle.get("stopped_at"))
    if sum((lot.quantity for lot in ledger.lots), Decimal("0")):
        raise LedgerError("Completed cycle retains unclosed virtual inventory")
    # Mark is irrelevant to zero inventory. Use an actual final execution price,
    # never the current position/mark of a later cycle or another account.
    final = next(item for item in executions if item.order_id == str(final_id))
    args = {"mark_price": final.quote_quantity / final.quantity, "position_quantity": "0"}
    marks = {}
    if scope.exchange == "BINANCE":
        # Binance supplies fee-free realizedPnl per trade. Bybit closedPnl is NOT
        # substituted: it already includes fees and allocated funding.
        args.update(exchange_realized_gross=sum((number(row.get("realizedPnl"), "realizedPnl")
            for row in raw), Decimal("0")), exchange_unrealized_gross="0")
        if ledger.paid_fees.get("BNB"):
            ticker = client.mark_price("BNBUSDT")
            if ticker.get("price") is not None:
                marks["BNB"] = ticker["price"]
    result = ledger.report(**args, fee_marks=marks)
    result["pairs"] = ordinary_pair_rows(ledger, executions, marks)
    result.update(historyFrom=start, historyTo=end, mode="APPLICATION",
                  fundingStatus="UNCONFIRMED", startingBasis="OWNED_FLAT_ENTRY")
    if result["status"] == "EXCHANGE_GROSS_UNCONFIRMED":
        result["status"] = "LOTS_READY_EXCHANGE_GROSS_UNCONFIRMED"
    return result


def ordinary_pair_rows(ledger, executions, fee_marks):
    """Group existing exact CELL_SELL allocations; no new matching/FIFO rule."""
    facts = {item.execution_id: item for item in executions}
    rows = {}
    with localcontext() as context:
        context.prec = 50
        for part in ledger.allocations:
            if part.role != 'CELL_SELL':
                continue
            buy, sell = facts[part.buy_execution_id], facts[part.sell_execution_id]
            row = rows.setdefault(part.sell_order_id, dict(
                orderId=part.sell_order_id, quantity=Decimal(0), buyCostUsdt=Decimal(0),
                sellProceedsUsdt=Decimal(0), feeByAsset={}, openedAtMs=buy.time_ms,
                closedAtMs=sell.time_ms))
            row['quantity'] += part.quantity
            row['buyCostUsdt'] += part.cost
            row['sellProceedsUsdt'] += part.proceeds
            row['openedAtMs'] = min(row['openedAtMs'], buy.time_ms)
            row['closedAtMs'] = max(row['closedAtMs'], sell.time_ms)
            for asset, fee in part.fees.items():
                row['feeByAsset'][asset] = row['feeByAsset'].get(asset, Decimal(0)) + fee
        for row in rows.values():
            row['buyPrice'] = row['buyCostUsdt'] / row['quantity']
            row['sellPrice'] = row['sellProceedsUsdt'] / row['quantity']
            row['grossUsdt'] = row['sellProceedsUsdt'] - row['buyCostUsdt']
            fee = _fees_usdt(row['feeByAsset'], fee_marks)
            row['netMarketUsdt'] = None if fee is None else row['grossUsdt'] - fee
    return sorted(rows.values(), key=lambda row: (row['closedAtMs'], row['orderId']))


def accounting_unavailable(error):
    """Explain a safe accounting block without leaking native technical IDs."""
    reason = str(error)
    if 'Unowned/external execution' in reason:
        return unconfirmed_accounting('Some historical fills have no confirmed link to this cycle. Ordinary pair accounting is not calculated; the exchange result is shown separately.')
    if 'source' in reason or 'original' in reason:
        return unconfirmed_accounting('The connection between the sale and the original purchase has not been confirmed. The pair\'s profit has not been calculated.')
    if 'inventory' in reason or 'quantity' in reason:
        return unconfirmed_accounting('Executions do not confirm the full volume of purchases and sales of the cycle. The profit of the pairs has not yet been calculated.')
    return unconfirmed_accounting('The full cycle fill and fee history could not be confirmed. The exchange result and Lifebuoy pairs are shown separately.')


def unconfirmed_accounting(reason="Fill history or purchase-lot linkage is not yet confirmed."):
    return {"version": VERSION, "mode": "APPLICATION", "status": "UNCONFIRMED", "error": reason}
