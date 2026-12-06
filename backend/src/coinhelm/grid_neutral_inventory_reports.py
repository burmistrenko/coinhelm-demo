"""Read-only allocated partial-cell reports for versioned Neutral inventory."""
from decimal import Decimal as D
from dataclasses import replace
from .grid_ledger import Scope
from .grid_cycle_economics import _executions,READ_ERRORS
from .grid_neutral_inventory import inventory,meta
from .exchange.grid_economics import grid_execution_fees
from .grid_lifebuoy_reports import execution_details


def attach(account,run,orders,trades,client):
    selected={str(o['exchange_order_id']):o for o in orders if o.get('exchange_order_id') and meta(o).get('role')=='CLOSING'}
    wanted={str(t['orderId']) for t in trades if t.get('orderId') and t.get('symbol')==run['symbol']} & set(selected)
    if not wanted:return
    reports={key:dict(pairType='GRID_CELL',pairId=str(selected[key]['id']),runId=str(run['run_id']),
        cycleNumber=run['cycle_number'],accountId=str(account['id']),accountTitle=account['title'],exchange=account['exchange'],symbol=run['symbol'],
        entrySide='Buy' if selected[key]['side']=='Sell' else 'Sell',status='UNKNOWN',workflowStatus='RUNNING',
        allocationPolicy=run['plan']['neutralInventoryPolicy'],message='The partial Neutral close needs source and fee reconciliation.') for key in wanted}
    try:
        scope=Scope(account['exchange'],str(account['id']),str(run['run_id']),run['symbol'],run['cycle_number'])
        start=int(run['created_at'].timestamp()*1000);end=client._clock_ms()
        history=client.execution_history_window(run['symbol'],start_ms=start,end_ms=end)
        fills,_=_executions(scope,orders,history,start,end)
        allocated=[];inventory(run['plan'],orders,fills,allocations=allocated)
        for key in wanted:
            shares=[a for a in allocated if a['closing'].order_id==key]
            if not shares:continue
            buy=[];sell=[];native=[];sources=[];source_fills=[];closing_fills=[]
            for a in shares:
                source_fills.append(a['source']);closing_fills.append(a['closing'])
                sources.append(dict(executionId=a['source'].execution_id,orderId=a['source'].order_id,quantity=str(a['quantity'])))
                for original in (a['source'],a['closing']):
                    fraction=a['quantity']/original.quantity
                    part=replace(original,quantity=a['quantity'],quote_quantity=original.quote_quantity*fraction,fee=original.fee*fraction)
                    (buy if part.side=='BUY' else sell).append(part)
                    native.append(dict(commission=str(part.fee),commissionAsset=part.fee_asset))
            fees,paid,marks=grid_execution_fees(scope,client,{str(i):v for i,v in enumerate(buy+sell)},native)
            gross=sum((v.quote_quantity for v in sell),D(0))-sum((v.quote_quantity for v in buy),D(0))
            qty=sum((a['quantity'] for a in shares),D(0));order=selected[key]
            if qty!=D(order['executed_quantity']):raise ValueError('The partial Neutral report quantity does not match.')
            source_orders={a['source'].order_id for a in shares};source_order=next(iter(source_orders)) if len(source_orders)==1 else None
            buy_id=source_order if order['side']=='Sell' else key;sell_id=key if order['side']=='Sell' else source_order
            reports[key].update(execution_details(buy,sell),status='COMPLETE',workflowStatus='DONE',timeBasis='NATIVE_EXECUTION_ALLOCATIONS',
                buyOrderId=buy_id,sellOrderId=sell_id,requestedBuyPrice=None,requestedSellPrice=None,
                requestedQuantity=str(qty),remainingQuantity='0',nativeOrderQuantity=str(order['quantity']),
                nativeOrderRemainingQuantity=str(D(order['quantity'])-D(order['executed_quantity'])),
                openedAtMs=min(f.time_ms for f in source_fills),closedAtMs=max(f.time_ms for f in closing_fills),
                closedAt=max(f.time_ms for f in closing_fills),sourceAllocations=sources,
                pairGrossUsdt=str(gross),pairNetBeforeFundingUsdt=str(gross-fees),
                feeByAsset={k:str(v) for k,v in paid.items()},feeMarks={k:v['price'] for k,v in marks.items()},
                feeValuation='CURRENT_BNB_MARK' if marks else 'NATIVE_USDT',
                message='The closed cell fraction is confirmed; sources and fees are allocated proportionally.')
    except READ_ERRORS:
        pass
    for trade in trades:
        key=str(trade.get('orderId'))
        if key in reports and trade.get('symbol')==run['symbol']:
            trade['gridPair']={**reports[key],'nativeRealizedPnlUsdt':trade.get('grossPnlUsdt')}
