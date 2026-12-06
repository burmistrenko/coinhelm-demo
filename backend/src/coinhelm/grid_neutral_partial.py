"""Signed-table adapter (SHORT and Neutral) of the shared partial-fill rule.

The decision itself is grid_partial_core.next_part, shared with ordinary LONG
(grid_partial_buys). This module only reads/writes neutral_grid_orders.

PARTIAL_SLICE_CLOSE_V1 for SHORT and Neutral.

Owner requirementexecuted parts of a partially filled Neutral
opening must not wait for the complete opening before receiving their own
closing order (the observed 32 SHORT -> 311 LONG -> 32 SHORT residual drift).
The eight independent cells, their saved boundaries, step, lot, budget and
leverage are unchanged; opposite openings are never withdrawn and closes are
never merged.

Rules:
- Only even-leg (opening) CELL rows of a non-SHORT, non-inventory Neutral plan
  frozen with partialFillPolicy=PARTIAL_SLICE_CLOSE_V1 are sliced.
- Newly executed quantity (exact native cumulative execution minus quantity
  already allocated to slices of this same order) receives one closing intent
  at the same boundary the full close would use. The slice is an ordinary
  Neutral cell leg of its own: after it fills, it reopens the same quantity at
  the source price, so the logical level may temporarily hold several native
  orders whose quantities sum to the saved cell lot.
- Each slice is journaled with an immutable cumulative endpoint; the unique
  (source, endpoint) index prevents allocating the same units twice.
- Quantities below the native lot step, minimum quantity or minimum notional
  wait. A slice is also deferred when it would leave an unsendable remainder.
- When the source finally fills (or is cancelled after a partial fill), its
  full close receives only the quantity not yet allocated to slices.
- Minimum NET for a part is the saved cell minimum * part / saved cell lot,
  as an explicit design decision.
"""
from decimal import Decimal

POLICY = 'PARTIAL_SLICE_CLOSE_V1'
ZERO = Decimal('0')


def _number(value):
    return Decimal(str(value))


def enabled(plan):
    if (plan or {}).get('partialFillPolicy') != POLICY or plan.get('neutralEightRestore'):
        return False
    return plan.get('gridType') == 'SHORT' or plan.get('neutralInventoryPolicy', 'LEGACY') == 'LEGACY'


def opening(plan, order):
    """SHORT opens with SELL on any leg (replenishment SELLs may be odd legs);
    Neutral opens on even legs in both directions."""
    if order.get('kind') != 'CELL' or order.get('interval_index') is None:
        return False
    if plan.get('gridType') == 'SHORT':
        return order['side'] == 'Sell'
    return order['leg'] % 2 == 0


def is_slice(order):
    return order.get('partial_source_id') is not None


def own_allocated(db, order_id):
    row = db.execute("""SELECT COALESCE(sum(quantity),0) AS q FROM neutral_grid_orders
        WHERE partial_source_id=%s""", (order_id,)).fetchone()
    return _number(row['q'])


def chain_ids(db, order):
    """The order and its same-leg retry ancestors (PostOnly re-attempts and
    remainder re-intents). Their slices all belong to one opening quantity."""
    ids, current, seen = [order['id']], order, set()
    while current.get('parent_id') and str(current['parent_id']) not in seen:
        seen.add(str(current['parent_id']))
        parent = db.execute('SELECT * FROM neutral_grid_orders WHERE id=%s AND run_id=%s',
                            (current['parent_id'], order['run_id'])).fetchone()
        if (not parent or parent['leg'] != order['leg'] or parent['side'] != order['side']
                or parent['interval_index'] != order['interval_index']):
            break
        ids.append(parent['id'])
        current = parent
    return ids


def chain_allocated(db, order):
    row = db.execute("""SELECT COALESCE(sum(quantity),0) AS q FROM neutral_grid_orders
        WHERE partial_source_id = ANY(%s::uuid[])""", ([str(i) for i in chain_ids(db, order)],)).fetchone()
    return _number(row['q'])


def closing_price(plan, order, native=None):
    """Same initial closing target as the full-close path in grid_neutral.reconcile.
    The send path re-checks/updates it with fresh native facts as for a full close."""
    side = 'Sell' if order['side'] == 'Buy' else 'Buy'
    index = order['interval_index']
    price = _number(order['response_price'] or plan['prices'][index + 1 if side == 'Sell' else index])
    from .grid_pair_step import enabled as source_step_enabled, price as source_step_price
    if side == 'Buy' and source_step_enabled(plan) and native and _number(native.get('avgPrice') or 0) > ZERO:
        price = source_step_price(_number(native['avgPrice']), plan['stepPct'], plan['priceTick'], direction=-1)
    return price


def allocate(db, client, run, order, executed, *, terminal, native=None):
    """Create at most one new closing part for newly executed quantity.

    Caller holds the run lock and the connection used for the order status
    update, so the status and the part intent commit together.
    """
    from .grid_neutral import intent, journal
    from .grid_partial_core import next_part
    if not enabled(run['plan']) or not opening(run['plan'], order):
        return None
    allocated = own_allocated(db, order['id'])
    price = closing_price(run['plan'], order, native)
    lot = client.instrument_info(run['symbol'])['list'][0]['lotSizeFilter']
    part, endpoint = next_part(executed=executed, allocated=allocated, requested=order['quantity'], lot=lot,
                               close_price=price, remainder_price=order['price'] or price,
                               resting=not terminal)
    if part is None:
        return None
    slice_no = db.execute("""SELECT COALESCE(max(slice),0)+1 AS n FROM neutral_grid_orders
        WHERE run_id=%s AND interval_index=%s""", (run['id'], order['interval_index'])).fetchone()['n']
    side = 'Sell' if order['side'] == 'Buy' else 'Buy'
    created = intent(db, run['id'], order['interval_index'], order['leg'] + 1, side, price, part,
                     response_price=order['price'], slice=slice_no,
                     partial_source=order['id'], partial_endpoint=endpoint)
    if created:
        journal(db, run['id'], 'PARTIAL_SLICE_CLOSE', dict(
            orderId=str(order['id']), sliceOrderId=str(created), slice=slice_no,
            executed=str(executed), allocatedBefore=str(allocated), quantity=str(part),
            endpoint=str(endpoint), price=str(price), terminal=terminal))
    return created


def full_close_quantity(db, order, total):
    """Quantity for the ordinary full close after slices of this opening."""
    return _number(total) - chain_allocated(db, order)


ACTIVE = {'WAITING', 'SUBMITTING', 'OPEN', 'UNCERTAIN', 'PENDING'}


def merge_plan(plan, orders):
    """once a cell is flat again, the reopening
    parts left by partial fills merge back into one order for the whole cell lot -
    one opening, one price. Returns [(keep_id, total, [drop_ids])].

    A cell merges only when every active row of that cell is a not-yet-sent WAITING
    opening at the same side and price, there are at least two of them, and their sum
    equals the saved cell lot exactly. Anything sent, closing or partly filled keeps
    the cell untouched.
    """
    lot = _number(plan['quantity'])
    cells = {}
    for o in orders:
        if o.get('kind') == 'CELL' and o.get('interval_index') is not None and o['status'] in ACTIVE:
            cells.setdefault(o['interval_index'], []).append(o)
    merges = []
    for rows in cells.values():
        if len(rows) < 2:
            continue
        if any(r['status'] != 'WAITING' or r.get('exchange_order_id') or _number(r.get('executed_quantity') or 0) != ZERO
               or not opening(plan, r) for r in rows):
            continue
        if len({(r['side'], _number(r['price'])) for r in rows}) != 1:
            continue
        total = sum((_number(r['quantity']) for r in rows), ZERO)
        if total != lot:
            continue
        keep = max(rows, key=lambda r: (_number(r['quantity']), str(r['id'])))
        merges.append((keep['id'], total, [r['id'] for r in rows if r['id'] != keep['id']]))
    return merges


def merge_parts(database, run, orders):
    """Apply merge_plan in one transaction. Demo and Live."""
    from psycopg.types.json import Jsonb
    from .grid_neutral import journal
    if run.get('status') != 'RUNNING' or not enabled(run['plan']):  # Live as well
        return 0
    merges = merge_plan(run['plan'], orders)
    if not merges:
        return 0
    with database.connect() as db:
        for keep, total, drops in merges:
            dropped = db.execute("""UPDATE neutral_grid_orders SET status='CANCELLED',
                    proof=COALESCE(proof,'{}'::jsonb) || %s, updated_at=now()
                WHERE id=ANY(%s::uuid[]) AND status='WAITING' AND exchange_order_id IS NULL RETURNING id""",
                (Jsonb({'mergedInto': str(keep), 'mergeReason': 'CELL_PARTS_MERGED'}), [str(d) for d in drops])).fetchall()
            if len(dropped) != len(drops):
                raise RuntimeError('Cell parts changed during the merge; retrying on the next pass.')
            kept = db.execute("""UPDATE neutral_grid_orders SET quantity=%s,
                    proof=COALESCE(proof,'{}'::jsonb) || %s, updated_at=now()
                WHERE id=%s AND status='WAITING' AND exchange_order_id IS NULL RETURNING id""",
                (total, Jsonb({'mergedParts': [str(d) for d in drops]}), keep)).fetchone()
            if not kept:
                raise RuntimeError('The cell changed during the merge; retrying on the next pass.')
            journal(db, run['id'], 'CELL_PARTS_MERGED', dict(orderId=str(keep), quantity=str(total),
                    merged=[str(d) for d in drops]))
    return len(merges)
