"""Display reconciliation inputs for a flat-start signed Neutral Grid."""
from .grid_cycle_economics import reconcile_cycle_economics
from .exchange.bybit import BybitError
from .grid_ledger import LedgerError, number


def neutral_economics_inputs(database, account, run_id):
    with database.connect() as db:
        run = db.execute("""
            SELECT id,symbol,status,created_at,short_cycle_number,plan->>'gridType' AS grid_type,
                   plan->>'makerFeeRate' AS planned_maker_rate,
                   plan->>'takerFeeRate' AS planned_taker_rate FROM neutral_grid_runs
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s
        """, (run_id, account['user_id'], account['id'])).fetchone()
        if not run:
            return None
        orders = db.execute("""
            SELECT id,exchange_order_id,side,status,executed_quantity
            FROM neutral_grid_orders WHERE run_id=%s ORDER BY id
        """, (run_id,)).fetchall()
        return run, orders


def neutral_working_economics(scope, run, orders, client):
    start = int(run['created_at'].timestamp() * 1000)
    return reconcile_cycle_economics(scope, orders, client, start, include_closed=True)


def neutral_market_close_quote(scope, run, orders, client, trading_mode):
    try:
        fees = client.fee_rate(scope.symbol).get('list') or []
    except BybitError:
        fees = []
    native = [row.get('takerFeeRate') for row in fees if row.get('symbol') == scope.symbol]
    rate = native[0] if len(native) == 1 else None
    if rate in (None, '') and trading_mode == 'DEMO' and len(native) <= 1:
        rate = run['planned_taker_rate']
    if rate in (None, ''):
        raise LedgerError('The exchange has not confirmed the current taker exit fee.')
    taker = number(rate, 'taker fee')
    if taker < 0:
        raise LedgerError('The exchange has not confirmed the current taker exit fee.')
    start = int(run['created_at'].timestamp() * 1000)
    quote = reconcile_cycle_economics(scope, orders, client, start, close_taker_rate=taker)
    makers = [row.get('makerFeeRate') for row in fees if row.get('symbol') == scope.symbol]
    maker = makers[0] if len(makers) == 1 else None
    if maker in (None, '') and trading_mode == 'DEMO' and len(makers) <= 1:
        maker = run.get('planned_maker_rate')
    quote['makerFeeRate'] = number(maker, 'maker fee') if maker not in (None, '') else None
    return quote
