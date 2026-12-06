"""Read-only residual closure groups, using native fills minus proved cell pairs.

No FIFO, average-cost allocation, projected tariff or funding allocation is made.
The final group contains only executions not already included in complete pairs.
"""
from decimal import Decimal,localcontext
from .grid_cycle_economics import _executions,READ_ERRORS
from .exchange.grid_economics import grid_execution_fees
from .grid_ledger import Scope,LedgerError
from .grid_lifebuoy_reports import execution_details
ZERO=Decimal(0)


def attach_residual_pairs(database,account,trades,client):
    ids=[str(t['orderId']) for t in trades if t.get('orderId')]
    if not ids:return
    with database.connect() as db:
        runs=db.execute("""SELECT DISTINCT n.* FROM neutral_grid_runs n JOIN neutral_grid_orders o ON o.run_id=n.id
            WHERE n.user_id=%s AND n.exchange_connection_id=%s AND o.kind IN ('TP','CLOSE')
            AND o.exchange_order_id=ANY(%s)""",(account['user_id'],account['id'],ids)).fetchall()
        for run in runs:
            orders=db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s ORDER BY created_at,id',(run['id'],)).fetchall()
            closing=[o for o in orders if o['kind'] in {'TP','CLOSE'} and o['executed_quantity']>0]
            if not closing:continue
            try:
                end=int((run.get('short_cycle_closed_at') or run['updated_at']).timestamp()*1000) if run['status']=='STOPPED' else client._clock_ms()
                start=int(run['created_at'].timestamp()*1000)
                history=client.execution_history_window(run['symbol'],start_ms=start,end_ms=end)
                reports=residual_reports(account,run,orders,history,client,start,end)
            except READ_ERRORS as exc:
                reports={str(o['exchange_order_id']):base_report(account,run,o,message=f'Closing the remaining quantity requires reconciliation: {exc}') for o in closing}
            for trade in trades:
                report=reports.get(str(trade['orderId']))
                if trade['symbol']==run['symbol'] and report:
                    trade['gridPair']={**report,'nativeRealizedPnlUsdt':trade.get('grossPnlUsdt')}


def base_report(account,run,order,*,message=None):
    return dict(pairType='GRID_RESIDUAL',pairId='residual:'+str(order['id']),accountId=str(account['id']),accountTitle=account['title'],
        exchange=account['exchange'],symbol=run['symbol'],runId=str(run['id']),cycleNumber=run['short_cycle_number'],
        entrySide='Buy' if order['side']=='Sell' else 'Sell',status='UNKNOWN',workflowStatus='STOPPED',timeBasis='JOURNAL_TIMESTAMP',
        closedAt=int(order['updated_at'].timestamp()*1000),requestedQuantity=str(order['executed_quantity']),
        requestedBuyPrice=None,requestedSellPrice=None,buyOrderId=None,sellOrderId=None,
        pairNetBeforeFundingUsdt=None,pairGrossUsdt=None,message=message or 'We are waiting for the complete confirmed closure of the Grid balance.')


def residual_reports(account,run,orders,history,client,start,end):
    closers=[o for o in orders if o['kind'] in {'TP','CLOSE'} and o['executed_quantity']>0]
    reports={str(o['exchange_order_id']):base_report(account,run,o) for o in closers}
    if not closers:return reports
    if run['status']!='STOPPED':
        for r in reports.values():r.update(status='PENDING',workflowStatus='RUNNING')
        return reports
    scope=Scope(account['exchange'],str(account['id']),str(run['id']),run['symbol'],run['short_cycle_number'])
    fills,raw=_executions(scope,orders,history,start,end)
    if sum((f.quantity if f.side=='BUY' else -f.quantity for f in fills.values()),ZERO)!=0:
        raise LedgerError('The cycle execution log does not confirm the zero balance.')
    from .grid_report_pairs import cell_pairs
    excluded=set();pair_count=0
    for parent, close in cell_pairs(run.get('plan', {}), orders):
        if close is None:continue
        if (parent['status']==close['status']=='FILLED' and parent['side']!=close['side']
                and parent['quantity']==close['quantity']==parent['executed_quantity']==close['executed_quantity']):
            keys={str(parent['exchange_order_id']),str(close['exchange_order_id'])}
            if excluded & keys:raise LedgerError('The executions are already assigned to another Grid pair.')
            excluded|=keys;pair_count+=1
    remaining={k:v for k,v in fills.items() if v.order_id not in excluded}
    if not remaining or sum((f.quantity if f.side=='BUY' else -f.quantity for f in remaining.values()),ZERO)!=0:
        raise LedgerError('Unassigned executions do not form a closed remainder group.')
    closing_ids={str(o['exchange_order_id']) for o in closers}
    last=max((f for f in remaining.values() if f.order_id in closing_ids),key=lambda f:(f.time_ms,f.order_id))
    rows=[r for r in raw if str(r['orderId']) not in excluded]
    buys=[f for f in remaining.values() if f.side=='BUY'];sells=[f for f in remaining.values() if f.side=='SELL']
    if not buys or not sells:raise LedgerError('Both sides of the balance are not confirmed.')
    with localcontext() as context:
        context.prec=50
        fee,paid,marks=grid_execution_fees(scope,client,remaining,rows)
        gross=sum((f.quote_quantity for f in sells),ZERO)-sum((f.quote_quantity for f in buys),ZERO)
        details=execution_details(buys,sells)
        for order in closers:
            report=reports[str(order['exchange_order_id'])]
            if str(order['exchange_order_id'])!=last.order_id:
                report.update(status='GROUP_MEMBER',message=f'The result of this part is included in the final closure of {last.order_id}.')
                continue
            source_ids={f.order_id for f in remaining.values() if f.order_id not in closing_ids}
            report.update(details,status='COMPLETE',workflowStatus='DONE',timeBasis='NATIVE_EXECUTIONS',closedAt=last.time_ms,
                pairGrossUsdt=str(gross),pairNetBeforeFundingUsdt=str(gross-fee),remainingQuantity='0',
                requestedQuantity=str(sum((o['executed_quantity'] for o in closers),ZERO)),sourceOrderIds=sorted(source_ids),
                closingOrderIds=sorted(closing_ids),excludedCompletedPairs=pair_count,
                buyOrderId=buys[0].order_id if len({f.order_id for f in buys})==1 else None,
                sellOrderId=sells[0].order_id if len({f.order_id for f in sells})==1 else None,
                feeByAsset={k:str(v) for k,v in paid.items()},feeMarks={k:v['price'] for k,v in marks.items()},
                feeValuation='CURRENT_BNB_MARK' if marks else 'NATIVE_USDT',
                feeValuedAtMs=client._clock_ms(),
                message=f'Unassigned executions and closing the remainder of the Grid. Completed pairs ({pair_count}) and funding are not included. Sources: {len(source_ids)}; closing orders: {len(closing_ids)}.')
    return reports
