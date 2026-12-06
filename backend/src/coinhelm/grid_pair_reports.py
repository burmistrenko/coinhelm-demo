"""Pair reports of closed Grid trades from the shared execution ledger. Read only.

One report function for every Grid type: the ledger says which source lot (the
entry side) each closing execution consumed, and the report is the same shape
the Neutral inventory report already uses (sourceAllocations, proportional
fees, NET before funding). LONG is the first user; SHORT and Neutral move to
this function when they move to the common engine, and their own report
modules are removed then. Nothing is guessed: a link that the saved orders and
the exchange executions do not prove becomes an UNKNOWN report with a reason.
"""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, localcontext

from .grid_accounting import accounting_unavailable, collect_cycle_ledger
from .grid_cycle_economics import READ_ERRORS
from .grid_ledger import LedgerError, Scope, _fees_usdt
from .grid_lifebuoy_reports import execution_details

ZERO = Decimal(0)
# A finished cycle is read up to its last own order; the margin covers clock
# skew between the local journal and the exchange.
CYCLE_END_MARGIN = timedelta(seconds=30)


def pair_reports(ledger, executions, orders, base, marks, *, entry_side='Buy'):
    """{closing exchange order id: report}; `orders` maps exchange order id -> saved order."""
    facts = {item.execution_id: item for item in executions}
    groups = {}
    for part in ledger.allocations:
        groups.setdefault(part.sell_order_id, []).append(part)
    reports = {}
    with localcontext() as context:
        context.prec = 50
        for closing_id, parts in groups.items():
            order = orders.get(closing_id)
            buys, sells, sources, fees = [], [], [], {}
            for part in parts:
                source, closing = facts[part.buy_execution_id], facts[part.sell_execution_id]
                buys.append(replace(source, quantity=part.quantity, quote_quantity=part.cost,
                                    fee=source.fee * part.quantity / source.quantity))
                sells.append(replace(closing, quantity=part.quantity, quote_quantity=part.proceeds,
                                     fee=closing.fee * part.quantity / closing.quantity))
                sources.append(dict(executionId=source.execution_id, orderId=source.order_id,
                                    quantity=str(part.quantity)))
                for asset, value in part.fees.items():
                    fees[asset] = fees.get(asset, ZERO) + value
            quantity = sum((part.quantity for part in parts), ZERO)
            gross = sum((part.gross for part in parts), ZERO)
            fee_usdt = _fees_usdt(fees, marks)
            residual = parts[0].role != 'CELL_SELL'
            source_orders = {item['orderId'] for item in sources}
            report = dict(base, pairType='GRID_RESIDUAL' if residual else 'GRID_CELL',
                pairId=('residual:' if residual else '') + (str(order['id']) if order else closing_id),
                entrySide=entry_side, status='COMPLETE', workflowStatus='DONE',
                timeBasis='NATIVE_EXECUTION_ALLOCATIONS', requestedBuyPrice=None, requestedSellPrice=None,
                requestedQuantity=str(quantity), remainingQuantity='0', sourceAllocations=sources,
                buyOrderId=next(iter(source_orders)) if len(source_orders) == 1 else None,
                sellOrderId=closing_id, pairGrossUsdt=str(gross),
                pairNetBeforeFundingUsdt=None if fee_usdt is None else str(gross - fee_usdt),
                feeByAsset={asset: str(value) for asset, value in fees.items()},
                feeMarks={asset: str(value) for asset, value in marks.items()},
                feeValuation='CURRENT_BNB_MARK' if marks else 'NATIVE_USDT',
                message='Closed quantity confirmed; sources and fees are allocated across exchange fills.')
            report.update(execution_details(buys, sells))
            report.update(closedAt=report['closedAtMs'])
            if order:
                report['nativeOrderQuantity'] = str(order['quantity'])
            if fee_usdt is None:
                report.update(status='UNKNOWN',
                              message='Fees have not been converted to USDT: no confirmed exchange rate. Pair NET is not shown.')
            reports[closing_id] = report
    return reports


def unknown_reports(base, closing_ids, message):
    return {key: dict(base, pairType='GRID_CELL', pairId='unconfirmed:' + key, entrySide='Buy',
                      status='UNKNOWN', workflowStatus='DONE', timeBasis='JOURNAL_TIMESTAMP',
                      requestedBuyPrice=None, requestedSellPrice=None, buyOrderId=None, sellOrderId=key,
                      pairGrossUsdt=None, pairNetBeforeFundingUsdt=None, message=message)
            for key in closing_ids}


def attach_long_pairs(database, account, trades, client):
    """Attach `gridPair` to closed trades of LONG Grid orders (CELL_SELL and the final close)."""
    identities = [str(trade['orderId']) for trade in trades if trade.get('orderId')]
    if not identities:
        return
    with database.connect() as db:
        cycles = db.execute('''SELECT DISTINCT o.run_id, o.symbol, o.cycle_number
            FROM grid_orders o JOIN grid_runs r ON r.id = o.run_id
            WHERE r.user_id = %s AND r.exchange_connection_id = %s AND o.exchange_order_id = ANY(%s)
              AND o.role IN ('CELL_SELL', 'FINAL_CLOSE')''',
            (account['user_id'], account['id'], identities)).fetchall()
    for cycle in cycles:
        reports = _cycle_reports(database, account, cycle, identities, client)
        for trade in trades:
            report = reports.get(str(trade.get('orderId')))
            if report and trade.get('symbol') == cycle['symbol']:
                trade['gridPair'] = {**report, 'nativeRealizedPnlUsdt': trade.get('grossPnlUsdt')}


def _cycle_reports(database, account, cycle, identities, client):
    with database.connect() as db:
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                            (cycle['run_id'], cycle['symbol'], cycle['cycle_number'])).fetchall()
        row = db.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                         (cycle['run_id'], cycle['symbol'])).fetchone()
        lifebuoys = db.execute('''SELECT * FROM grid_lifebuoys
            WHERE run_id=%s AND symbol=%s AND cycle_number=%s''',
            (cycle['run_id'], cycle['symbol'], cycle['cycle_number'])).fetchall()
    own = {str(o['exchange_order_id']): o for o in orders if o.get('exchange_order_id')}
    wanted = [key for key in identities if key in own and own[key]['role'] in {'CELL_SELL', 'FINAL_CLOSE'}]
    base = dict(runId=str(cycle['run_id']), cycleNumber=cycle['cycle_number'], accountId=str(account['id']),
                accountTitle=account['title'], exchange=account['exchange'], symbol=cycle['symbol'])
    try:
        if not row:
            raise LedgerError('Source order is unconfirmed')
        scope = Scope(account['exchange'], str(account['id']), str(cycle['run_id']), cycle['symbol'], cycle['cycle_number'])
        same = row['cycle_number'] == cycle['cycle_number']
        active = same and row['status'] not in {'STOPPED', 'STOPPED_BY_SL'}
        end = client._clock_ms() if active else int(
            (max(o['updated_at'] for o in orders) + CYCLE_END_MARGIN).timestamp() * 1000)
        # The symbol row keeps the final close of its CURRENT cycle only.
        final_id = row.get('final_close_order_id') if same and not active else None
        ledger, executions, raw, _ = collect_cycle_ledger(
            scope, dict(cycle=row, orders=orders, lifebuoys=lifebuoys), client,
            end_ms=end, final_id=final_id)
        marks = {}
        if ledger.paid_fees.get('BNB'):
            ticker = client.mark_price('BNBUSDT')
            if ticker.get('price') is not None:
                marks['BNB'] = ticker['price']
        reports = pair_reports(ledger, executions, own, base, marks)
        return {key: reports[key] for key in wanted if key in reports} | unknown_reports(
            base, [key for key in wanted if key not in reports],
            'The closing order has not been allocated to the original BUY fills.')
    except (LedgerError, *READ_ERRORS) as exc:
        return unknown_reports(base, wanted, accounting_unavailable(exc)['error'])
