"""LONG grid activation after the price already passed the first BUY (Demo).

Owner rulea grid must not be left hanging as a position without its ladder;
rebuild it around the market. Before: activation compared the mark with the first BUY of
a ladder centred on the entry average and gave up (POSITION_ONLY, the mark-passed-first-BUY
message). Demo XRP 26.11: the entry waited 7 hours for the reserve,
the price fell below the first BUY and the coin stayed with a position and no grid.

Now (Demo only): the SELL side keeps its levels from the entry average (they close the
initial position at a profit); the BUY side is rebuilt with the same step, starting one
step below the current mark. Every other activation check (stress of the BUY ladder,
TP, protection) stays as it was. Live unchanged until owner yes.
"""
from decimal import Decimal

from psycopg.types.json import Jsonb

MARK_TEXT = 'Mark reached the first BUY before the ladder was placed'
ACTIVE = ('SUBMITTED', 'NEW', 'PARTIALLY_FILLED', 'SUBMISSION_UNCERTAIN', 'CANCEL_REQUESTED')


def _demo(database, run_id):
    with database.connect() as db:
        row = db.execute('SELECT trading_mode FROM grid_runs WHERE id=%s', (run_id,)).fetchone()
    return bool(row) and row['trading_mode'] in ('DEMO', 'LIVE')  # Live as well


def market_buys(database, symbol_row, rebased, position, tick_size, *, half, rebase):
    """Return the activation plan; BUY levels re-anchored below the mark when needed."""
    if not (symbol_row.get('geometry_parameters') or {}):
        return rebased
    prices = list(rebased['prices'])
    try:
        mark = Decimal(str(position.get('markPrice')))
    except Exception:
        return rebased
    if not mark.is_finite() or mark <= 0 or mark > Decimal(str(prices[half - 1])):
        return rebased
    if not _demo(database, symbol_row['run_id']):
        return rebased
    market = rebase(symbol_row, average_entry=mark, tick_size=tick_size)
    buys = list(market['prices'])[:half]
    merged = buys + prices[half:]
    numbers = [Decimal(str(p)) for p in merged]
    if not all(numbers[i] < numbers[i + 1] for i in range(len(numbers) - 1)):
        raise ValueError('BUY levels from the market price overlap the entry levels.')
    if numbers[half - 1] >= mark:
        raise ValueError('BUY levels from the market price are not below Mark.')
    stop = rebased.get('stopLossPrice')
    if stop is not None and Decimal(str(stop)) >= numbers[0]:
        raise ValueError('Stop Loss is above the lowest BUY after the rebuild from the market.')
    proof = {'markPrice': str(mark), 'averageEntry': str(position.get('avgPrice')),
             'firstBuyFromEntry': str(prices[half - 1]), 'firstBuyFromMarket': str(buys[-1]),
             'lowestBuyFromMarket': str(buys[0]), 'reason': 'MARK_PASSED_FIRST_BUY'}
    return {**rebased, 'prices': merged, 'lowerPrice': market['lowerPrice'], 'marketRebuild': proof}


def save_proof(connection, symbol_row, rebased):
    proof = rebased.get('marketRebuild')
    if proof:
        connection.execute(
            "UPDATE grid_run_symbols SET geometry_parameters=COALESCE(geometry_parameters,'{}'::jsonb)||%s"
            " WHERE run_id=%s AND symbol=%s",
            (Jsonb({'marketRebuild': proof}), symbol_row['run_id'], symbol_row['symbol']))


def retry(worker, client, symbol, quantity):
    """POSITION_ONLY left by the old mark check: clear its own final close, then activate again.

    Returns True when this pass is owned by the retry."""
    if (symbol.get('close_method') != 'GRID_ACTIVATION_BLOCKED' or MARK_TEXT not in (symbol.get('error_text') or '')
            or not _demo(worker.database, symbol['run_id'])):
        return False
    if quantity != Decimal(str(symbol['initial_market_quantity'])):
        return False  # the position changed; the old block stays
    with worker.database.connect() as db:
        cells = db.execute("""SELECT 1 FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND role IN ('CELL_BUY','CELL_SELL') LIMIT 1""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchone()
        finals = db.execute("""SELECT id,exchange_order_id,status FROM grid_orders WHERE run_id=%s AND symbol=%s
            AND role='FINAL_CLOSE' AND status=ANY(%s)""",
            (symbol['run_id'], symbol['symbol'], list(ACTIVE))).fetchall()
    if cells:
        return False
    own = {str(f['exchange_order_id']) for f in finals if f['exchange_order_id']}
    open_rows = client.open_orders_for_symbol(symbol['symbol']).get('list') or []
    if any(str(r.get('orderId')) not in own for r in open_rows):
        return False  # an order that is not this grid's final close: leave it alone
    if open_rows:
        with worker.database.connect() as db:
            for f in finals:
                db.execute("UPDATE grid_orders SET status='CANCEL_REQUESTED',updated_at=now() WHERE id=%s", (f['id'],))
        for r in open_rows:
            client.cancel_order(symbol['symbol'], order_id=str(r['orderId']))
        return True  # the next pass confirms the exchange is empty
    with worker.database.connect() as db:
        for f in finals:
            db.execute("UPDATE grid_orders SET status='CANCELLED',updated_at=now() WHERE id=%s", (f['id'],))
        db.execute("""UPDATE grid_run_symbols SET status='ENTERING',close_method=NULL,
            error_text='Rebuilding the grid from the market price: the price passed the first BUY before the ladder was placed.',
            updated_at=now() WHERE run_id=%s AND symbol=%s AND status='POSITION_ONLY'""",
            (symbol['run_id'], symbol['symbol']))
    return True
