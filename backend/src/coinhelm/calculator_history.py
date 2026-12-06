"""Read-only Calculator journal backed by exact exchange close IDs."""

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation


def _close_key(row):
    return row["symbol"], str(row.get("final_close_order_id") or "")


def calculator_close_ids(rows):
    ids = defaultdict(set)
    for row in rows:
        symbol, order_id = _close_key(row)
        if order_id and row["status"] != "ENTRY_CANCELLED":
            ids[symbol].add(order_id)
    return {symbol: sorted(order_ids) for symbol, order_ids in ids.items()}


def _quantity(value):
    try:
        quantity = Decimal(str(value))
        return quantity if quantity.is_finite() and quantity > 0 else None
    except InvalidOperation:
        return None


def calculator_history_items(rows, closed_trades, exchange):
    trades = defaultdict(list)
    for trade in closed_trades:
        if trade.get("orderId"):
            trades[(trade.get("symbol"), str(trade["orderId"]))].append(trade)
    owners = Counter(_close_key(row) for row in rows)
    quantity_key = "quantity" if exchange == "BINANCE" else "closedQuantity"
    net_key = "netPnlMarketUsdt" if exchange == "BINANCE" else "closedPnl"
    items = []
    for row in rows:
        key = _close_key(row)
        candidates = trades.get(key, ())
        cancelled = row["status"] == "ENTRY_CANCELLED"
        trade = candidates[0] if not cancelled and owners[key] == len(candidates) == 1 else {}
        closed_quantity = _quantity(trade.get(quantity_key))
        filled_quantity = _quantity(row.get("filled_quantity"))
        full_close = closed_quantity is not None and closed_quantity == filled_quantity
        inputs = row.get("input_payload") or {}
        quote = row.get("quote_payload") or {}
        facts = quote.get("facts") or {}
        economics = quote.get("economics") or {}
        protection = quote.get("positionProtection") or {}
        items.append({
            "id": str(row["id"]),
            "symbol": row["symbol"],
            "direction": row["direction"],
            "orderKind": row["order_kind"],
            "status": row["status"],
            "createdAt": row["created_at"],
            "completedAt": row["completed_at"],
            "closedAt": trade.get("closedAt") or row["completed_at"],
            "entryOrderId": row.get("exchange_order_id"),
            "closeOrderId": key[1] or None,
            "filledQuantity": filled_quantity,
            "closedQuantity": closed_quantity,
            "entryPrice": trade.get("entryPrice") or row.get("active_entry_price"),
            "exitPrice": trade.get("exitPrice"),
            "takeProfit": protection.get("takeProfit", row.get("take_profit_price")),
            "stopLoss": protection.get("stopLoss", row.get("active_stop_loss_price")),
            "leverage": inputs.get("leverage"),
            "net": trade.get(net_key) if full_close else None,
            "gross": trade.get("grossPnlUsdt") if full_close else None,
            "fees": trade.get("feeByAsset") if full_close else None,
            "partialClose": bool(closed_quantity is not None and not full_close),
            "closeFacts": {field: trade.get(field) for field in (
                "grossPnlUsdt", net_key, "openFee", "closeFee", "feeMarketUsdt", "feeByAsset",
            )},
            "plan": {
                "entryPrice": facts.get("entryPrice"),
                "takeProfit": facts.get("takeProfitPrice"),
                "stopLoss": facts.get("stopLossPrice"),
                "takeProfitPct": inputs.get("takeProfitPct"),
                "stopLossPct": inputs.get("stopLossPct"),
                "quantity": economics.get("quantity"),
                "notional": economics.get("notional"),
                "margin": economics.get("margin"),
                "capitalReserved": economics.get("capitalReserved"),
                "fundingHours": inputs.get("fundingHours"),
                "fundingCost": economics.get("fundingCost"),
                "breakEvenPrice": economics.get("breakEvenPrice"),
                "netAtTakeProfit": economics.get("netAtTakeProfit"),
                "plannedLossAtStopLoss": economics.get("plannedLossAtStopLoss"),
                "riskReward": economics.get("riskReward"),
                "entryFee": economics.get("entryFee"),
                "takeProfitFee": economics.get("takeProfitFee"),
                "stopLossFee": economics.get("stopLossFee"),
                "feeSource": facts.get("feeSource"),
            },
            "message": row.get("error_text"),
        })
    return items
