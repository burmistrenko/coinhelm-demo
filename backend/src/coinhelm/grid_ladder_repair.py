"""Repair of the LONG BUY ladder after a missed cell.

A BUY that the market ran below is never chased to the market. Instead the whole BUY ladder is
re-aligned from the current market with the saved step: the nearest BUY stands one step below the
best sell price, every other BUY follows with the same step. Resting BUYs are moved one price
amendment per pass through the existing price-edit mechanism (grid_order_price) in the order the
existing auto-shift uses (grid_ladder_layout.next_amendment); the lost cell, which has no order on
the exchange, only gets its new price and is then placed by the normal waiting-cell retry.

The regular auto-shift (always following the price) stays a separate setting; this repair does not
depend on it. The anchor only ever moves down while a repair is running, so a bounce never makes the
ladder chase the market upward.
"""
import logging
from decimal import Decimal, ROUND_DOWN
from psycopg.types.json import Jsonb
from .exchange.bybit import BybitError
from .grid_ledger import number
from .grid_ladder_layout import next_amendment
from .grid_shift import ACTIVE, ladder_step

log = logging.getLogger(__name__)


def _reason(worker, order_id, text):
    from .grid_worker import _waiting_reason
    _waiting_reason(worker.database, order_id, text)


def _pct(value):
    return format(Decimal(str(value)).quantize(Decimal('0.01')), 'f')


def _text(value):
    return format(value.normalize(), 'f') if isinstance(value, Decimal) else str(value)


def supervise(worker, client, symbol, position):
    """Return True when this pass was spent on the repair (the caller must not run other ladder moves)."""
    if not symbol.get('run_id') or symbol.get('status') != 'RUNNING':
        return False
    # Demo and Live alike.
    if worker._buy_is_paused(symbol):
        return False
    with worker.database.connect() as c:
        rows = c.execute("""SELECT o.* FROM grid_orders o WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND role='CELL_BUY' AND side='Buy' AND status=ANY(%s)
            AND NOT EXISTS (SELECT 1 FROM grid_lifebuoys l WHERE l.batch_id=o.extra_buy_batch_id)""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'], list(ACTIVE))).fetchall()
    waiting = [o for o in rows if o['status'] == 'WAITING_POST_ONLY' and not o.get('exchange_order_id')
               and number(o.get('executed_quantity') or 0, 'fill') == 0]
    if not waiting:
        return False
    try:
        book = client.orderbook(symbol['symbol'], limit=1)
        ask = number(book['a'][0][0], 'ask')
        bid = number(book['b'][0][0], 'bid')
        if not 0 < bid < ask:
            return False
    except (BybitError, ValueError, KeyError, IndexError, TypeError):
        return False
    flagged = lambda o: bool((o.get('proof') or {}).get('repair'))
    lost = [o for o in waiting if number(o['price'], 'price') >= ask or flagged(o)]
    if not lost:
        return False
    try:
        return _repair(worker, client, symbol, rows, waiting, lost, ask)
    except (BybitError, ValueError, KeyError, TypeError, ArithmeticError, StopIteration) as exc:
        text = f'Aligning the grid: waiting — {exc}'
        for o in lost:
            _reason(worker, o['id'], text)
        return True


def _repair(worker, client, symbol, rows, waiting, lost, ask):
    from . import grid_order_price as edits
    if edits.reconcile_pending(worker, client, symbol):
        return True  # An earlier amendment is still being confirmed by the exchange.
    with worker.database.connect() as c:
        levels = c.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s',
                           (symbol['run_id'], symbol['symbol'])).fetchall()
    instrument = next(i for i in client.instrument_info(symbol['symbol'])['list'] if i['symbol'] == symbol['symbol'])
    tick = number(instrument['priceFilter']['tickSize'], 'tick')
    step = ladder_step(levels, tick)
    resting = [o for o in rows if o['status'] in ('NEW', 'SUBMITTED') and o.get('exchange_order_id')]
    if any(o['status'] not in ('NEW', 'SUBMITTED', 'WAITING_POST_ONLY')
           or number(o.get('executed_quantity') or 0, 'fill') != 0 for o in rows):
        raise ValueError('one of the BUYs is being filled or reconciled')
    # The anchor (nearest BUY) is one step below the best sell price and only moves down during a repair.
    anchor = (ask / tick).to_integral_value(rounding=ROUND_DOWN) * tick - step
    for o in lost:
        saved = (o.get('proof') or {}).get('repair', {}).get('anchor')
        if saved:
            anchor = min(anchor, number(saved, 'anchor'))
    tp = number(symbol['take_profit_price'], 'TP')
    cells = sorted(resting + waiting, key=lambda o: (-number(o['price'], 'price'), str(o['id'])))
    ranks = {str(o['id']): k for k, o in enumerate(cells, 1)}
    targets = {str(o['id']): anchor - step * (k - 1) for o, k in ((o, ranks[str(o['id'])]) for o in cells)}
    if any(t <= 0 or t >= tp for t in targets.values()):
        raise ValueError('the whole ladder with the original step does not fit below the TP')
    top = max(targets.values())
    note = (f'Aligning the grid: the market ran below this BUY (best ask {_text(ask)}). The BUY does not chase the market; the whole BUY ladder moves down from the market with step {_text(step)}, the nearest BUY will stand at {_text(top)}.')
    for o in lost:
        with worker.database.connect() as c:
            c.execute("UPDATE grid_orders SET proof=COALESCE(proof,'{}'::jsonb)||%s WHERE id=%s",
                      (Jsonb({'repair': {'anchor': str(anchor)}}), o['id']))
        _reason(worker, o['id'], note)
    proposal = [dict(id=str(o['id']), nativeId=str(o['exchange_order_id']), side='Buy', rank=ranks[str(o['id'])],
                     rungKey=f"cell:{o['level_index'] if o.get('level_index') is not None else o['id']}", before=str(o['price']),
                     target=str(targets[str(o['id'])]), quantity=str(o['quantity']))
                for o in resting]
    changed = [v for v in proposal if Decimal(v['before']) != Decimal(v['target'])]
    if changed:
        item = next_amendment(proposal, resting, step)
        if item is None:
            raise ValueError('the rung waits for the neighbouring order to move')
        checked = dict(symbol, _ladder_repair=True)
        q = edits.quote(worker, client, checked, item['nativeId'], item['target'])
        if q.get('status') == 'MARGIN_REQUIRED':
            # Moving the ladder down lengthens the stress range: with less than the target margin the cells wait
            # (protection), they are not forced. Show the exchange-based figures instead of a generic refusal.
            text = (f"Aligning the grid: cells are not moved — after the move the distance to liquidation is {_pct(q['distanceAfterBuysPct'])}% against a target of {_pct(q['targetPct'])}%, the margin reserve is short by {_pct(q['marginRequiredUsdt'])} USDT ({_pct(q['availableUsdt'])} free).")
            for o in lost:
                _reason(worker, o['id'], text)
            return False
        if q.get('status') != 'QUOTED':
            raise ValueError(q.get('message') or 'the move needs confirmed margin')
        with worker.database.connect() as c:
            edit = c.execute('SELECT * FROM grid_order_price_edits WHERE id=%s', (q['editId'],)).fetchone()
        result = edits.apply(worker, client, checked, edit)
        log.info('ladder_repair symbol=%s %s -> %s %s', symbol['symbol'], item['before'], item['target'], result.get('status'))
        return True
    # Every resting BUY stands on its target: only now the waiting cells get their new prices and
    # go out through the normal retry (budget and 3% protection checks included).
    for o in waiting:
        target = targets[str(o['id'])]
        with worker.database.connect() as c:
            c.execute("""UPDATE grid_orders SET price=%s,
                proof=COALESCE(proof,'{}'::jsonb) - 'repair', updated_at=now()
                WHERE id=%s AND status='WAITING_POST_ONLY'""", (target, o['id']))
        if o in lost:
            _reason(worker, o['id'], f'Aligning the grid: the grid is aligned from the market, the cell took its place in the row at {_text(target)} and goes to the exchange.')
    return False
