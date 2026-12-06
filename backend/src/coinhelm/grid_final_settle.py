"""Settle obsolete LONG final-close rows against the exchange (Demo).

Demo ADA 26.11: the journal kept a final close for 12262 as NEW and three revisions as
CANCEL_REQUESTED for hours while none of them was on the exchange (only the 6241 revision
was). Replacements cancel the previous revision, but nothing confirmed the result during
the cycle; the only cleanup ran at cycle end and only for Bybit.

Now (Demo): each pass, a FINAL_CLOSE row of this cycle that is not among the exchange's
open orders is checked by its exact order history. Exchange says cancelled/rejected with
zero executed quantity -> CANCELLED. Anything executed, or no exact history row -> left
untouched (fills stay with the existing accounting). Live unchanged until owner yes.
"""
from decimal import Decimal

PENDING = ['NEW', 'CANCEL_REQUESTED', 'PARTIALLY_FILLED']
GONE = {'Cancelled', 'Canceled', 'Rejected', 'Deactivated', 'Expired'}
LIMIT = 5


def settle(worker, client, symbol, open_rows):
    from .grid_long_market_rebuild import _demo
    open_ids = {str(r.get('orderId') or '') for r in open_rows}
    open_links = {str(r.get('orderLinkId') or '') for r in open_rows}
    with worker.database.connect() as db:
        rows = db.execute("""SELECT id,exchange_order_id,order_link_id,status FROM grid_orders
            WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='FINAL_CLOSE' AND order_type='Limit'
              AND status=ANY(%s) ORDER BY created_at""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'], PENDING)).fetchall()
    stale = [r for r in rows if str(r['exchange_order_id'] or '') not in open_ids
             and str(r['order_link_id'] or '') not in open_links]
    if not stale or not _demo(worker.database, symbol['run_id']):
        return 0
    settled = 0
    for row in stale[:LIMIT]:
        link, exchange_id = str(row['order_link_id'] or ''), str(row['exchange_order_id'] or '')
        if not link:
            continue
        history = client.order_history(symbol['symbol'], link).get('list') or []
        exact = next((h for h in history if str(h.get('orderLinkId') or '') == link
                      or (exchange_id and str(h.get('orderId') or '') == exchange_id)), None)
        if exact is None or str(exact.get('orderStatus') or '') not in GONE:
            continue
        if Decimal(str(exact.get('cumExecQty') or '0')) != 0:
            continue
        with worker.database.connect() as db:
            db.execute("UPDATE grid_orders SET status='CANCELLED',updated_at=now() WHERE id=%s AND status=ANY(%s)",
                       (row['id'], PENDING))
        settled += 1
    return settled
