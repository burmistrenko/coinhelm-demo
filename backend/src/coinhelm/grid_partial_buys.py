"""Allocate only newly confirmed BUY inventory, including partial fills.

Caller holds the run lock. Committed SELL intentions reserve quantity even
while waiting or uncertain; execution callbacks cannot allocate it a second time.
"""
from decimal import Decimal, ROUND_DOWN
from .grid_ledger import number
from .grid_buy_pause import exact_buy_fact
from .grid_partial_core import next_part, part_minimum

ZERO = Decimal('0')


def enabled(client, symbol):
    return getattr(client, 'exchange', '') in {'BINANCE','BYBIT'} and symbol.get('partial_buy_sells_enabled', False)


def reconcile_partial_buys(worker, client, symbol, levels):
    if not enabled(client, symbol):
        return set()
    scope = (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])
    with worker.database.connect() as db:
        sources = db.execute('''SELECT b.*,
            COALESCE((SELECT sum(CASE WHEN s.status='POST_ONLY_REPLACED' THEN COALESCE(s.executed_quantity,0) ELSE s.quantity END) FROM grid_orders s WHERE s.paired_order_id=b.id
              AND s.role='CELL_SELL'),0) AS allocated_quantity
            FROM grid_orders b WHERE b.run_id=%s AND b.symbol=%s AND b.cycle_number=%s
              AND NOT b.trading_retired
              AND b.role='CELL_BUY' AND b.status IN
              ('SUBMITTED','NEW','PARTIALLY_FILLED','SUBMISSION_UNCERTAIN','FILLED',
               'BUY_PAUSE_CANCELLED','PAUSE_CANCEL_REQUESTED','CANCEL_REQUESTED','CANCELLED','REJECTED')
            ORDER BY b.created_at''',scope).fetchall()
    instruments = None
    handled = set()
    for source in sources:
        allocated = number(source['allocated_quantity'], 'allocated BUY quantity')
        requested = number(source['quantity'], 'BUY quantity')
        if allocated > requested:
            raise ValueError('Partial SELL orders exceed the volume of the original BUY.')
        if source['status']=='FILLED' and allocated==requested:
            handled.add(str(source['id']))
            continue
        facts = client.order_history(symbol['symbol'],order_link_id=source['order_link_id']).get('list') or []
        # the owner's quantity/price change of this same BUY on the
        # exchange is recorded first (Demo only), so the exact check below compares to it.
        # Active orders are in the open-orders list, not in the order history.
        if source['status'] in {'SUBMITTED','NEW','PARTIALLY_FILLED'}:
            from .grid_owner_amend import accept, accept_open
            native = [row for row in facts if str(row.get('orderId')) == str(source.get('exchange_order_id'))]
            if (len(native) == 1 and accept(worker.database, source, native[0])) or accept_open(worker.database, client, source):
                requested = number(source['quantity'], 'BUY quantity')
                if allocated > requested:
                    raise ValueError('Partial SELL orders exceed the volume of the original BUY.')
        if not facts:
            continue
        fact, cumulative = exact_buy_fact(source, facts)
        if cumulative < allocated:
            raise ValueError('The exchange has not yet confirmed the volume reserved by partial SELL orders.')
        state = fact['orderStatus']
        if state not in {'New','PartiallyFilled','Filled','Cancelled','Deactivated','Rejected'}:
            continue
        if state=='Filled' and cumulative!=requested:
            raise ValueError('A full BUY fill is not confirmed by quantity.')
        if cumulative==ZERO and state in {'Cancelled','Deactivated','Rejected'}:
            continue
        handled.add(str(source['id']))
        terminal = state in {'Cancelled','Deactivated','Rejected'}
        status = ('FILLED' if state=='Filled' else 'BUY_PAUSE_CANCELLED'
                  if terminal and source['status'] in {'BUY_PAUSE_CANCELLED','PAUSE_CANCEL_REQUESTED'}
                  else 'CANCELLED' if terminal else 'PARTIALLY_FILLED' if cumulative else 'NEW')
        with worker.database.connect() as db:
            db.execute('''UPDATE grid_orders SET status=%s,executed_quantity=%s,
                exchange_order_id=%s,updated_at=now() WHERE id=%s''',
                (status,cumulative,str(fact['orderId']),source['id']))
        if cumulative-allocated<=ZERO:
            continue
        if instruments is None:
            instruments = client.instrument_info(symbol['symbol']).get('list') or []
        instrument = next((v for v in instruments if v.get('symbol')==symbol['symbol']),{})
        lot = instrument.get('lotSizeFilter') or {}
        level = source['level_index']+1
        # Shared partial-fill rule for all Grid types (grid_partial_core).
        guard = bool(symbol.get('partial_remainder_guard'))
        delta, endpoint = next_part(executed=cumulative, allocated=allocated, requested=requested, lot=lot,
            close_price=levels[level],
            remainder_price=(source.get('price') or levels[source['level_index']]) if guard else levels[level],
            resting=state in {'New','PartiallyFilled'}, remainder_guard=guard)
        if delta is None:
            continue  # Dust/unsendable remainder waits under the existing final TP.
        minimum = part_minimum(symbol['min_net_profit_usdt'], delta, symbol['quantity_per_cell'])
        pricing = dict(symbol,quantity_per_cell=delta,min_net_profit_usdt=minimum)
        worker._place_cell(client,pricing,side='Sell',level_index=level,price=levels[level],
                           paired_order_id=str(source['id']),source_fill_quantity=allocated+delta,
                           cell_min_net_usdt=minimum)
    return handled
