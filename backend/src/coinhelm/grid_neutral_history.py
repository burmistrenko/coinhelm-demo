"""Completed Neutral runs in the shared Grid archive, scoped to one account."""
from collections import defaultdict

from .grid_cycle_economics import READ_ERRORS, completed_flat_cycle_cash
from .grid_ledger import LedgerError, Scope, number
from .grid_short import is_short, reduce_only


def completed_neutral_runs(database, user_id, account_id, *, run_id=None):
    with database.connect() as db:
        rows = db.execute("""
            SELECT id AS run_id, symbol, 'STOPPED' AS status, created_at AS started_at,
                   COALESCE(short_cycle_closed_at, updated_at) AS stopped_at, short_cycle_number,
                   snapshot, plan, protection_trigger, exit_mode, stop_when_flat
            FROM neutral_grid_runs
            WHERE user_id=%s AND exchange_connection_id=%s AND status IN ('STOPPED','RESTARTING')
                AND (%s::uuid IS NULL OR id=%s::uuid)
            ORDER BY stopped_at DESC LIMIT 100
        """, (user_id, account_id, run_id, run_id)).fetchall()
        if not rows:
            return []
        orders = db.execute("""
            SELECT id, run_id, kind, side, status, quantity, executed_quantity, avg_price, price,
                   exchange_order_id, order_link_id, time_in_force, created_at, updated_at, proof
            FROM neutral_grid_orders WHERE run_id=ANY(%s::uuid[]) ORDER BY created_at, id
        """, ([row['run_id'] for row in rows],)).fetchall()
    by_run = defaultdict(list)
    for order in orders:
        by_run[order['run_id']].append(order)
    return [(row, by_run[row['run_id']]) for row in rows]


def completed_neutral_row(account, run, orders, client=None):
    exchange = account['exchange']
    run_id = str(run['run_id'])
    trigger = run['protection_trigger'] or {}
    final = next((order for order in reversed(orders)
                  if order['kind'] in {'CLOSE','TP'} and order['status'] == 'FILLED'
                  and order['exchange_order_id']), None)
    has_fills = any(order['executed_quantity'] > 0 for order in orders)
    close_method = trigger.get('reason') or ('STOP_SYMBOL' if final or not has_fills else 'GRID_CELLS')
    if final and final['kind']=='TP':close_method='TAKE_PROFIT'
    if run.get('stop_when_flat'):
        close_method = 'STOP_WHEN_FLAT'
    row = {
        'run_id': run_id, 'symbol': run['symbol'], 'status': run['status'], 'cycle_number': run['short_cycle_number'],
        'cycle_start_number': 0,  # New manual signed run starts at zero; predecessors carry automatic cycles.
        'grid_type': 'SHORT' if is_short(run['plan']) else 'NEUTRAL',
        'sell_strategy': run['plan'].get('config',{}).get('closingStrategy','POSITION_AVERAGE') if is_short(run['plan']) else None,
        'exchange': exchange, 'trading_mode': account['trading_mode'],
        'started_at': run['started_at'], 'stopped_at': run['stopped_at'], 'close_method': close_method,
        'completed_cells': run['snapshot'].get('pairs'),
        'neutral_inventory_policy': run['plan'].get('neutralInventoryPolicy'),
        'final_close_order_id': str(final['exchange_order_id']) if final else None,
        'final_close_quantity': final['executed_quantity'] if final else None,
        'final_close_price': final['avg_price'] if final else None,
        'history_warning': 'The exchange result has not yet been confirmed.',
    }
    if trigger.get('explanation'):
        # an emergency close keeps its reason in the history.
        row['close_explanation'] = trigger['explanation']
    if trigger.get('reason')=='LIQUIDATION':
        native=trigger.get('liquidationOrders') or []
        row.update(close_method='LIQUIDATION',final_close_order_id=str(native[-1]['orderId']) if native else None,
            final_close_quantity=trigger.get('quantity'),final_close_price=trigger.get('averagePrice'),
            liquidation_native_closed_pnl_usdt=trigger.get('nativeClosedPnlUsdt'),
            history_warning='Liquidation is confirmed by the exchange. The full Grid cash-flow result requires separate reconciliation; exchange closedPnl must not be substituted for cycle NET.')
        if client is not None:
            try:
                from .grid_liquidation_cash import completed_liquidation_cash
                scope = Scope(exchange, str(account['id']), run_id, run['symbol'], row['cycle_number'])
                row.update(completed_liquidation_cash(scope, orders, trigger, client,
                    start_ms=int(run['started_at'].timestamp()*1000), end_ms=int(run['stopped_at'].timestamp()*1000)))
                row['history_warning'] = None
            except READ_ERRORS as exc:
                row['history_warning'] = f'Liquidation confirmed. The full total requires reconciliation: {exc}'
        return row
    if client is not None:
        try:
            if number(run['snapshot'].get('signedQuantity'), 'rest of the grid') != 0:
                raise LedgerError('The journal did not confirm the zero balance at completion.')
            scope = Scope(exchange, str(account['id']), run_id, run['symbol'], row['cycle_number'])
            row.update(completed_flat_cycle_cash(
                scope, orders, client,
                start_ms=int(run['started_at'].timestamp() * 1000),
                end_ms=int(run['stopped_at'].timestamp() * 1000),
            ))
            row['history_warning'] = (
                'Funding requires reconciliation with the exchange.' if row['funding_usdt'] is None else None
            )
        except LedgerError as exc:
            row['history_warning'] = str(exc)
        except READ_ERRORS:
            pass

    return row


def completed_neutral_report(account, run, orders, row):
    plan = run['plan']
    prices = plan.get('prices') or []
    report_orders = []
    entry_price = None
    entry_quantity = None
    for order in orders:
        final_close = order['kind'] == 'CLOSE'
        entry = order['kind'] == 'ENTRY'
        if entry:
            entry_quantity = order['quantity']
            if order['executed_quantity'] > 0:
                entry_price = order['avg_price']
        report_orders.append({
            'id': str(order['id']), 'created_at': order['created_at'], 'updated_at': order['updated_at'],
            'side': order['side'], 'status': order['status'],
            'role': 'FINAL_CLOSE' if final_close else 'ENTRY' if entry else 'CELL_BUY' if order['side'] == 'Buy' else 'CELL_SELL',
            'order_type': 'Market' if order['price'] is None else 'Limit',
            'price': order['avg_price'] if final_close or (entry and order['executed_quantity'] > 0) else order['price'],
            'quantity': order['executed_quantity'] if final_close else order['quantity'],
            'executed_quantity': order['executed_quantity'],
            'exchange_order_id': str(order['exchange_order_id']) if order['exchange_order_id'] else None,
            'order_link_id': order['order_link_id'], 'post_only': order['price'] is not None and order['time_in_force'] != 'FOK',
            'reduce_only': reduce_only(order, plan),
        })
    return {
        'cycle': row, 'reportAccountId': str(account['id']), 'plan_available': bool(plan),
        'plan': {
            'sell_strategy': plan.get('config',{}).get('closingStrategy','POSITION_AVERAGE') if is_short(plan) else None,
            'investment_usdt': plan.get('budget'), 'leverage': plan.get('leverage'),
            'grid_count': len(prices) - 1 if prices else None,
            'center_price': (prices[plan['centerIndex']] if is_short(plan) and prices else
                             prices[len(prices)//2] if len(prices) >= 3 and len(prices) % 2 else None),
            'first_entry_price': entry_price,
            'initial_market_quantity': entry_quantity,
            'initial_tp_reserve_quantity': (entry_quantity / (plan['centerIndex'] + 1)
                                            if is_short(plan) and entry_quantity is not None else None),
            'lower_price': prices[0] if prices else None, 'upper_price': prices[-1] if prices else None,
            'step_pct': plan.get('stepPct'), 'quantity_per_cell': plan.get('quantity'),
            'maker_fee_rate': plan.get('makerFeeRate'), 'taker_fee_rate': plan.get('takerFeeRate'),
        },
        'levels': [{'level_index': i, 'price': price} for i, price in enumerate(prices)],
        'orders': report_orders,
    }
