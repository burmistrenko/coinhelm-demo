"""Persisted directional closing policy; exchange adapters keep native facts."""
from decimal import Decimal

PAIRS = 'SOURCE_PAIRS_V1'


def paired(plan):
    return plan.get('config', {}).get('closingStrategy', 'POSITION_AVERAGE') == PAIRS


def short_source(run, order, database):
    """Only reconciled filled SELL inventory can back its own closing BUY.

    Cancel/retry rows may sit between a fill and its response; walk only the
    same run/interval and never infer source cost from current position average.
    """
    current = order
    seen = set()
    with database.connect() as db:
        while current.get('parent_id'):
            identity = str(current['parent_id'])
            if identity in seen:
                raise ValueError('The pair\'s chain has not been confirmed.')
            seen.add(identity)
            source = db.execute('SELECT * FROM neutral_grid_orders WHERE id=%s AND run_id=%s',
                                (current['parent_id'], run['id'])).fetchone()
            if not source or source['interval_index'] != order['interval_index']:
                raise ValueError('The source of the pair has not been confirmed.')
            if source['side'] == 'Sell':
                if (source['status'] != 'FILLED' or not source.get('exchange_order_id')
                        or Decimal(str(source.get('avg_price') or 0)) <= 0
                        or Decimal(str(source.get('executed_quantity') or 0)) < Decimal(str(order['quantity']))):
                    raise ValueError('We are waiting for the confirmed execution of SELL of our pair.')
                return Decimal(str(source['avg_price']))
            current = source
        if current.get('partial_source_id'):
            # Shared partial-fill rule: a closing part is backed by the executed
            # part of its still-resting (or terminal) opening SELL.
            source = db.execute('SELECT * FROM neutral_grid_orders WHERE id=%s AND run_id=%s',
                                (current['partial_source_id'], run['id'])).fetchone()
            if (not source or source['side'] != 'Sell' or source['interval_index'] != order['interval_index']
                    or not source.get('exchange_order_id') or Decimal(str(source.get('avg_price') or 0)) <= 0
                    or Decimal(str(source.get('executed_quantity') or 0)) < Decimal(str(current['partial_endpoint']))):
                raise ValueError('Waiting for a confirmed partial fill of this pair\'s own SELL.')
            return Decimal(str(source['avg_price']))
    # Initial closing inventory is allocated from the exactly confirmed entry.
    if current.get('leg', 0) != 0:
        raise ValueError('There is no confirmed SELL for the BUY pair.')
    entry = Decimal(str(run['plan']['entryReference']))
    if entry <= 0:
        raise ValueError('The initial SELL price has not been confirmed.')
    return entry
