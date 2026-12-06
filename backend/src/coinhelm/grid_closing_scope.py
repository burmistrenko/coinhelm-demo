"""Read-only native closing IDs shared by Binance and Bybit Grid reporting."""
from decimal import Decimal, InvalidOperation


def _positive(value):
    try:
        amount = Decimal(str(value))
        return amount.is_finite() and amount > 0
    except (InvalidOperation, TypeError, ValueError):
        return False


def observed_sell_id(session):
    identity = str(session.get('sell_order_id') or '')
    if not identity:
        return None
    obs = session.get('observation') or {}
    if str(obs.get('sellOrderId') or '') == identity and _positive(obs.get('sellQuantity')):
        return identity
    # Old completions may predate the observational checkpoint. Their exact
    # native execution identity remains usable without trusting saved NET.
    for result in session.get('rounds') or []:
        if (isinstance(result, dict) and str(result.get('sellOrderId') or '') == identity
                and _positive(result.get('soldQuantity', result.get('quantity')))):
            return identity
    return None


def attach_lifebuoy_closes(database, user_id, account_id, state):
    if not state or not any(s.get('cycle_generation') for s in state.get('symbols', [])):
        return state
    with database.connect() as db:
        sessions = db.execute('''SELECT l.run_id,l.symbol,l.cycle_number,l.cycle_generation,
            l.sell_order_id,l.observation,l.rounds
            FROM grid_lifebuoys l JOIN grid_runs r ON r.id=l.run_id
            WHERE r.user_id=%s AND r.exchange_connection_id=%s AND l.sell_order_id IS NOT NULL''',
            (user_id, account_id)).fetchall()
    symbols = []
    for symbol in state['symbols']:
        ids = {identity for session in sessions
               if all(str(session.get(k)) == str(symbol.get(k))
                      for k in ('run_id', 'symbol', 'cycle_number', 'cycle_generation'))
               and (identity := observed_sell_id(session))}
        symbols.append({**symbol, 'lifebuoy_closed_order_ids': sorted(ids)})
    return {**state, 'symbols': symbols}


def working_closing_order_ids(symbol):
    return sorted({str(o['exchange_order_id']) for o in symbol.get('orders', [])
                   if o.get('role') == 'CELL_SELL' and o.get('exchange_order_id')
                   and str(o.get('status') or '').startswith('FILLED')}
                  | {str(identity) for identity in symbol.get('lifebuoy_closed_order_ids', []) if identity})
