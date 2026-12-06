"""Deterministic placement priority; never changes targets or admission."""
from decimal import Decimal


def nearest_first(rows, center, *, closing_side=None):
    reference = Decimal(str(center))
    if not reference.is_finite() or reference <= 0:
        raise ValueError('The Grid center for the placement queue has not been confirmed.')

    def key(row):
        price = Decimal(str(row['price']))
        if not price.is_finite() or price <= 0:
            raise ValueError('The price of the cell for the placement queue has not been confirmed.')
        side = row.get('side') or ('Buy' if price < reference else 'Sell')
        return (closing_side is not None and side != closing_side,
                abs(price - reference), side, str(row.get('id', row.get('level_index', ''))))

    return sorted(rows, key=key)


def prioritize_waiting_slots(rows, center, *, closing_side=None):
    """Keep reconciliation slots intact; reorder only unsent ordinary intentions."""
    waiting = iter(nearest_first([r for r in rows if r['status'] == 'WAITING_POST_ONLY'],
                                 center, closing_side=closing_side))
    return [next(waiting) if r['status'] == 'WAITING_POST_ONLY' else r for r in rows]
