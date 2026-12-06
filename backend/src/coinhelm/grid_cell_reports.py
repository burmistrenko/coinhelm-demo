"""Read-only signed Grid cell pairs attached to exact Dashboard trade identities."""
from decimal import Decimal, localcontext

from .exchange.bybit import BybitError
from .exchange.grid_economics import grid_execution_fees
from .grid_cycle_economics import _executions
from .grid_ledger import LedgerError, Scope
from .grid_lifebuoy_reports import execution_details


READ_ERRORS = (BybitError, ValueError, ArithmeticError, KeyError, TypeError)


def attach_cell_pairs(database, account, trades, client):
    identities = [str(trade['orderId']) for trade in trades if trade.get('orderId')]
    if not identities:
        return
    from .grid_residual_reports import attach_residual_pairs
    attach_residual_pairs(database,account,trades,client)
    # LONG (grid_orders): separate branch from the shared ledger; SHORT/Neutral code stays as it is
    # until they move to the common engine.
    from .grid_pair_reports import attach_long_pairs
    attach_long_pairs(database,account,trades,client)
    with database.connect() as db:
        runs = db.execute('''
            SELECT DISTINCT n.id AS run_id,n.symbol,n.short_cycle_number AS cycle_number,n.plan,n.created_at
            FROM neutral_grid_runs n JOIN neutral_grid_orders o ON o.run_id=n.id
            WHERE n.user_id=%s AND n.exchange_connection_id=%s
              AND o.exchange_order_id=ANY(%s)
        ''', (account['user_id'], account['id'], identities)).fetchall()
        if not runs:
            return
        rows = db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=ANY(%s::uuid[])',
                          ([run['run_id'] for run in runs],)).fetchall()
    from .grid_report_pairs import cell_pairs
    orders = {row['id']: row for row in rows}
    pairs = []
    for run in runs:
        from .grid_neutral_inventory import enabled as inventory_enabled
        if inventory_enabled(run['plan']) or run['plan'].get('neutralEightRestore'):
            from .grid_neutral_inventory_reports import attach
            attach(account,run,[o for o in rows if o['run_id']==run['run_id']],trades,client)
        from .grid_neutral_inventory import meta as inventory_meta
        # Migration preserves the old persisted pairs and their reports. Only
        # new metadata-owned orders use execution-allocation reports.
        legacy=[o for o in rows if o['run_id']==run['run_id'] and not inventory_meta(o)]
        for entry, exit_order in cell_pairs(run['plan'], legacy):
            if any(str(o['exchange_order_id']) in identities for o in (entry, exit_order) if o):
                pairs.append({**run, 'entry_id': entry['id'], 'exit_id': exit_order['id'] if exit_order else None})
    windows = {}
    end = client._clock_ms()
    for pair in pairs:
        entry = orders[pair['entry_id']]
        symbol = pair['symbol']
        start = int(entry['created_at'].timestamp() * 1000)
        windows[symbol] = min(windows.get(symbol, start), start)
    histories = {}
    for symbol, start in windows.items():
        try:
            histories[symbol] = client.execution_history_window(symbol, start_ms=start, end_ms=end)
        except READ_ERRORS:
            histories[symbol] = None
    for pair in pairs:
        entry = orders[pair['entry_id']]
        exit_order = orders.get(pair['exit_id'])
        report = _pair_report(account, pair, entry, exit_order, histories[pair['symbol']], client, end)
        native_ids = {str(order['exchange_order_id']) for order in (entry, exit_order)
                      if order and order['exchange_order_id']}
        for trade in trades:
            if trade['symbol'] == pair['symbol'] and str(trade['orderId']) in native_ids:
                trade['gridPair'] = {**report, 'nativeRealizedPnlUsdt': trade.get('grossPnlUsdt')}


def _pair_report(account, pair, entry, exit_order, history, client, end):
    by_side = {order['side']: order for order in (entry, exit_order) if order}
    report = dict(pairType='GRID_CELL', pairId=str(entry['id']), accountId=str(account['id']),
        accountTitle=account['title'], exchange=account['exchange'], symbol=pair['symbol'],
        runId=str(pair['run_id']), cycleNumber=pair['cycle_number'], entrySide=entry['side'],
        status='PENDING', workflowStatus='RUNNING', timeBasis='JOURNAL_TIMESTAMP',
        closedAt=int((exit_order or entry)['updated_at'].timestamp() * 1000),
        buyOrderId=str(by_side['Buy']['exchange_order_id']) if by_side.get('Buy', {}).get('exchange_order_id') else None,
        sellOrderId=str(by_side['Sell']['exchange_order_id']) if by_side.get('Sell', {}).get('exchange_order_id') else None,
        requestedBuyPrice=str(by_side['Buy']['price']) if by_side.get('Buy') else None,
        requestedSellPrice=str(by_side['Sell']['price']) if by_side.get('Sell') else None,
        requestedQuantity=str(entry['quantity']), pairNetBeforeFundingUsdt=None, pairGrossUsdt=None,
        message='We expect full execution of both sides of the Grid pair.')
    if entry['status'] in {'CANCELLED', 'REJECTED'}:
        report.update(status='UNKNOWN', message='The pair\'s original order completed without being fully executed.')
        return report
    if not exit_order or exit_order['status'] not in {'FILLED', 'CANCELLED', 'REJECTED'}:
        return report
    report.update(status='UNKNOWN', message='Grid pair executions or fees require reconciliation.')
    try:
        if (entry['status'] != 'FILLED' or exit_order['status'] != 'FILLED'
                or entry['side'] == exit_order['side'] or entry['quantity'] != exit_order['quantity']
                or entry['executed_quantity'] != entry['quantity']
                or exit_order['executed_quantity'] != exit_order['quantity'] or history is None):
            return report
        scope = Scope(account['exchange'], str(account['id']), str(pair['run_id']), pair['symbol'], pair['cycle_number'])
        owned = {str(order['exchange_order_id']) for order in (entry, exit_order) if order['exchange_order_id']}
        window = {**history, 'list': [row for row in history['list'] if str(row.get('orderId')) in owned]}
        with localcontext() as context:
            context.prec = 50
            fills, raw = _executions(scope, [entry, exit_order], window,
                                     int(entry['created_at'].timestamp() * 1000), end)
            buys = [fill for fill in fills.values() if fill.side == 'BUY']
            sells = [fill for fill in fills.values() if fill.side == 'SELL']
            if not buys or not sells:
                raise LedgerError('Both sides of the pair are not confirmed.')
            fee, paid, marks = grid_execution_fees(scope, client, fills, raw)
            gross = sum((fill.quote_quantity for fill in sells), Decimal(0)) - sum(
                (fill.quote_quantity for fill in buys), Decimal(0))
            details = execution_details(buys, sells)
            entry_fills = buys if entry['side'] == 'Buy' else sells
            exit_fills = sells if entry['side'] == 'Buy' else buys
            details.update(openedAtMs=min(fill.time_ms for fill in entry_fills),
                           closedAtMs=max(fill.time_ms for fill in exit_fills))
            report.update(details, status='COMPLETE', workflowStatus='DONE', timeBasis='NATIVE_EXECUTIONS',
                closedAt=details['closedAtMs'], remainingQuantity='0', pairGrossUsdt=str(gross),
                pairNetBeforeFundingUsdt=str(gross - fee), feeByAsset={asset: str(amount) for asset, amount in paid.items()},
                feeMarks={asset: mark['price'] for asset, mark in marks.items()},
                feeValuation='CURRENT_BNB_MARK' if marks else 'NATIVE_USDT', message=None)
    except READ_ERRORS:
        pass
    return report
