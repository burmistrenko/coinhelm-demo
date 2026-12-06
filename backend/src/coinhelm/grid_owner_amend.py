"""Owner amendment of a LONG grid order on the exchange (parity with SHORT/Neutral).

The SAME native order (exact id and link, same side, Limit, same reduce-only) changed only in
quantity or price is the owner's decision: the grid records the native values, keeps the order
where the owner put it (manual_price stops trailing/shifts from moving it back) and journals
the change in grid_orders.proof.ownerAmends. Nothing is sent to the exchange here.
Anything else (other side/type/reduce-only, a pending own price edit, unreadable numbers) is left
untouched: this function only ever writes native facts that the exchange itself confirmed.
"""
from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from psycopg.types.json import Jsonb

# 'Filled': the owner changed the quantity while the order rested and it filled before the grid
# noticed; the filled history row carries the amended quantity (cumExecQty == qty is checked below).
ACTIVE_NATIVE = {'New', 'PartiallyFilled', 'Filled'}
# Demo and Live.
ENABLED_MODES = {'DEMO', 'LIVE'}


def _num(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def accept(database, order: dict[str, Any], fact: dict[str, Any]) -> bool:
    """Record the owner's quantity/price change of `order` from the exact native `fact`. True if recorded."""
    if (not order.get('exchange_order_id') or str(fact.get('orderId') or '') != str(order['exchange_order_id'])
            or fact.get('orderLinkId') != order.get('order_link_id')
            or fact.get('orderStatus') not in ACTIVE_NATIVE
            or fact.get('side') != order.get('side')
            or (fact.get('symbol') not in (None, order.get('symbol')))
            or (fact.get('orderType') not in (None, 'Limit'))
            or (fact.get('reduceOnly') is not None and bool(fact['reduceOnly']) != bool(order.get('reduce_only')))):
        return False
    qty, price = _num(fact.get('qty')), _num(fact.get('price'))
    if qty is None or price is None or qty <= 0 or price <= 0:
        return False
    executed = _num(fact.get('cumExecQty')) or Decimal(0)
    if executed > qty:
        return False
    old_qty, old_price = _num(order.get('quantity')), _num(order.get('price'))
    if old_qty == qty and old_price == price:
        return False
    with database.connect() as connection:
        mode = connection.execute(
            "SELECT ec.trading_mode FROM grid_runs r JOIN exchange_connections ec ON ec.id=r.exchange_connection_id WHERE r.id=%s",
            (order['run_id'],)).fetchone()
        if not mode or mode['trading_mode'] not in ENABLED_MODES:
            return False
        pending = connection.execute(
            "SELECT 1 FROM grid_order_price_edits WHERE order_id=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')",
            (order['id'],)).fetchone()
        if pending:
            return False  # our own price edit is in flight: it owns the difference
        entry = {'nativeOrderId': str(fact['orderId']),
                 'before': {'quantity': str(old_qty), 'price': str(old_price)},
                 'after': {'quantity': str(qty), 'price': str(price), 'timeInForce': fact.get('timeInForce')}}
        connection.execute(
            """UPDATE grid_orders SET quantity=%s, price=%s,
                      manual_price = manual_price OR %s, updated_at=now(),
                      proof = COALESCE(proof,'{}'::jsonb) || jsonb_build_object('ownerAmended', true,
                              'ownerAmends', COALESCE(proof->'ownerAmends','[]'::jsonb) || %s::jsonb)
               WHERE id=%s""",
            (qty, price, old_price != price, Jsonb([{'event': 'OWNER_AMEND_ACCEPTED', **entry}]), order['id']))
    order['quantity'], order['price'] = qty, price
    if old_price != price:
        order['manual_price'] = True
    return True


def accept_open(database, client, order: dict[str, Any]) -> bool:
    """Active orders are not in the exchange order history (Bybit returns no rows for them),
    so the user's change is read from the exact row of the open-orders list. A failed read changes nothing."""
    reader = getattr(client, 'open_orders_for_symbol', None)
    if reader is None or not order.get('exchange_order_id'):
        return False
    try:
        rows = reader(order['symbol']).get('list')
    except Exception:  # never let this extra read break the normal reconciliation
        logging.getLogger(__name__).warning('owner_amend_read_failed order=%s', order.get('id'))
        return False
    if not isinstance(rows, list):
        return False
    exact = [row for row in rows if str(row.get('orderId')) == str(order['exchange_order_id'])]
    return len(exact) == 1 and accept(database, order, exact[0])
