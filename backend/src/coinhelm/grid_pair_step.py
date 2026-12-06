"""Versioned one configured percentage step from the actual own opening fill."""
from .grid_ledger import number
from .multi_grid import _snap_up, _snap_down

POLICY = 'ACTUAL_SOURCE_STEP_V1'
LEGACY = 'LEGACY'
INITIAL_LADDER = 'INITIAL_ENTRY_LADDER_V1'


def initial_ladder(plan):
    return (plan.get('initialClosePolicy') or (plan.get('geometry_parameters') or {}).get('initialClosePolicy')
            or plan.get('config', {}).get('_initialClosePolicy')) == INITIAL_LADDER


def initial_steps(plan, index, *, direction):
    geometry = plan.get('geometry_parameters') or plan
    center = geometry['buyCells'] if direction == 1 else geometry['centerIndex']
    steps = (int(index) - int(center)) * direction
    if steps < 1:
        raise ValueError('The initial ladder level has not been confirmed.')
    return steps


class SourceStepBlocked(ValueError):
    def __init__(self, message, target_price):
        super().__init__(message)
        self.target_price = target_price


def enabled(plan):
    marker = plan.get('pairClosePolicy') or (plan.get('geometry_parameters') or {}).get('pairClosePolicy')
    return marker == POLICY and (plan.get('sell_strategy', plan.get('sellStrategy')) == 'SOURCE_PAIRS_V1'
        or plan.get('gridType') == 'SHORT' and plan.get('config', {}).get('closingStrategy') == 'SOURCE_PAIRS_V1')


def price(entry, step_pct, tick, *, direction, steps=1):
    entry, step_pct, tick = (number(v, 'own source step') for v in (entry, step_pct, tick))
    if direction not in (-1, 1) or min(entry, tick) <= 0 or not 0 < step_pct < 100:
        raise ValueError('The actual opening price, step or tick of the pair is unconfirmed.')
    if type(steps) is not int or steps < 1:
        raise ValueError('The initial step number has not been confirmed.')
    raw = entry * (1 + direction * steps * step_pct / 100)
    if raw <= 0:
        raise ValueError('The initial step must be positive.')
    return (_snap_up if direction == 1 else _snap_down)(raw, tick)


def target(entry, step_pct, tick, quantity, opening_fee, closing_rate, minimum, *, direction, steps=1):
    result = price(entry, step_pct, tick, direction=direction, steps=steps)
    return checked_target(result, entry, quantity, opening_fee, closing_rate, minimum, direction=direction)


def checked_target(result, entry, quantity, opening_fee, closing_rate, minimum, *, direction):
    result = number(result, 'confirmed closing target')
    entry, quantity, opening_fee, closing_rate, minimum = (number(v, 'own source cost')
        for v in (entry, quantity, opening_fee, closing_rate, minimum))
    if result <= 0 or direction not in (-1,1) or quantity <= 0 or min(opening_fee, minimum) < 0 or not 0 <= closing_rate < 1:
        raise ValueError('The pair quantity, fees or minimum are unconfirmed.')
    net = direction * (result - entry) * quantity - opening_fee - result * quantity * closing_rate
    if net < minimum:
        raise ValueError('One step from the pair\'s own entry price does not cover actual fees and minimum NET. The target is not moved farther away.')
    return result


def passive(target_price, book, *, direction):
    bid, ask = (number(book[k][0][0], 'book') for k in ('b', 'a'))
    if not 0 < bid < ask:
        raise ValueError('The order book for the exact pair target is unconfirmed.')
    if direction == 1 and target_price <= bid or direction == -1 and target_price >= ask:
        raise ValueError('The exact pair target is currently marketable; PostOnly is waiting for a passive price. The target stays unchanged.')


def quoted(entry, step_pct, tick, quantity, maker, taker, minimum, *, direction):
    return target(entry, step_pct, tick, quantity, number(entry, 'entry') * number(quantity, 'quantity') * number(taker, 'taker'),
                  maker, minimum, direction=direction)


def guard_long(worker, client, symbol):
    """Read-only validation of existing strict closes; never silently reprice."""
    if not enabled(symbol):
        return True
    with worker.database.connect() as db:
        orders = db.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s
            AND cycle_number=%s AND role='CELL_SELL'
            AND status IN ('NEW','SUBMITTED','PARTIALLY_FILLED','WAITING_POST_ONLY','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED')""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchall()
    try:
        for order in orders:
            if order['status'] in {'PARTIALLY_FILLED','SUBMISSION_UNCERTAIN','CANCEL_REQUESTED'}:
                raise ValueError('First confirm execution of the exact source-pair cell.')
            expected, admitted = worker._live_safe_sell_target(client, dict(symbol, quantity_per_cell=order['quantity']),
                order['price'], paired_order_id=order.get('paired_order_id'), level_index=order['level_index'])
            if not admitted or expected != number(order['price'], 'closing price'):
                raise ValueError('The current pair target does not match one step from its own opening price; new entries are blocked.')
        return True
    except (ValueError, KeyError, ArithmeticError, TypeError) as exc:
        with worker.database.connect() as db:
            db.execute('UPDATE grid_run_symbols SET error_text=%s WHERE run_id=%s AND symbol=%s',
                ('The source-pair cell is awaiting reconciliation: '+str(exc), symbol['run_id'], symbol['symbol']))
        return False
