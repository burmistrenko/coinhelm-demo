"""Canonical, read-only cell ownership shared by pair and residual reports."""
from .grid_short import is_short


def cell_pairs(plan, orders):
    """Yield unique persisted source/child links; never infer by price or time.

    SHORT replenishment SELL owns the following BUY, including odd source legs.
    Initial inventory BUY closes remain in cycle residual accounting with ENTRY.
    Neutral retains its original two-sided, even-leg opening convention.
    Ambiguous children are deliberately unconfirmed rather than selected by order.
    """
    children = {}
    for order in orders:
        children.setdefault(order.get('parent_id'), []).append(order)
    for source in orders:
        if source['kind'] != 'CELL':
            continue
        if is_short(plan):
            if source['side'] != 'Sell':
                continue
        elif source['leg'] % 2:
            continue
        candidates = [o for o in children.get(source['id'], [])
            if o['kind'] == 'CELL' and o['run_id'] == source['run_id']
            and o['interval_index'] == source['interval_index']
            and o['leg'] == source['leg'] + 1 and o['side'] != source['side']]
        yield source, candidates[0] if len(candidates) == 1 else None
