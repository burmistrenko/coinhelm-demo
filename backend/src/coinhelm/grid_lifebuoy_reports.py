"""Read-only canonical recovery attribution. Never substitutes native cash PnL."""
from decimal import Decimal, InvalidOperation
import time
from psycopg.types.json import Jsonb


def decimal(value):
    if value is None or isinstance(value, (float, bool)):
        return None
    try:
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except (ValueError, InvalidOperation):
        return None


def observe(database, identity, side, fact, quantity, position_quantity=None):
    # Observational checkpoint only: none of these fields authorize trading.
    prefix='buy' if side=='BUY' else 'sell'
    values={prefix+'Quantity':str(quantity),prefix+'Status':fact['orderStatus'],
            prefix+'OrderId':str(fact['orderId']),prefix+'ObservedAtMs':int(time.time()*1000)}
    if position_quantity is not None:
        values['positionQuantity']=str(position_quantity)
    with database.connect() as c:
        c.execute('UPDATE grid_lifebuoys SET observation=observation || %s WHERE id=%s',
                  (Jsonb(values),identity))


def execution_rows(items):
    return [dict(executionId=f.execution_id,orderId=f.order_id,quantity=str(f.quantity),
                 quoteQuantity=str(f.quote_quantity),feeAsset=f.fee_asset,fee=str(f.fee),timeMs=f.time_ms)
            for f in items]


def observe_executions(database, identity, side, fact, fills):
    # Save each verified leg immediately; a later SELL reconciliation may fail.
    quantity=sum((f.quantity for f in fills),Decimal(0))
    if quantity<=0:
        return
    prefix='buy' if side=='BUY' else 'sell'
    values={prefix+'OrderId':str(fact['orderId']),prefix+'Quantity':str(quantity),
            prefix+'Price':str(sum((f.quote_quantity for f in fills),Decimal(0))/quantity),
            prefix+'Executions':execution_rows(fills)}
    with database.connect() as c:
        c.execute('UPDATE grid_lifebuoys SET observation=observation || %s WHERE id=%s',
                  (Jsonb(values),identity))


def execution_details(buys, sells):
    qty=sum((f.quantity for f in buys),Decimal(0))
    return dict(buyPrice=str(sum((f.quote_quantity for f in buys),Decimal(0))/qty),
                sellPrice=str(sum((f.quote_quantity for f in sells),Decimal(0))/qty),
                acquiredQuantity=str(qty),soldQuantity=str(sum((f.quantity for f in sells),Decimal(0))),
                openedAtMs=min(f.time_ms for f in buys),closedAtMs=max(f.time_ms for f in sells),
                feeValuedAtMs=int(time.time()*1000),executions={'buy':execution_rows(buys),'sell':execution_rows(sells)})


def report_row(session):
    rounds=session.get('rounds') or []
    result=rounds[0] if isinstance(rounds,list) and len(rounds)==1 and isinstance(rounds[0],dict) else {}
    obs=session.get('observation') if isinstance(session.get('observation'),dict) else {}
    bought=decimal(result.get('acquiredQuantity',result.get('quantity',obs.get('buyQuantity'))))
    sold=decimal(result.get('soldQuantity',result.get('quantity',obs.get('sellQuantity'))))
    if sold is None and session.get('sell_link_id') is None:
        sold=Decimal(0)  # durable journal proves no SELL was sent
    net,gross=decimal(result.get('pairNetBeforeFundingUsdt')),decimal(result.get('pairGrossUsdt'))
    fees=result.get('feeByAsset')
    fee_valid=isinstance(fees,dict) and bool(fees) and all(decimal(v) is not None for v in fees.values())
    marks=result.get('feeMarks') or {}
    valuation_valid=fee_valid and (
        (set(fees)=={'USDT'} and result.get('feeValuation')=='NATIVE_USDT')
        or (set(fees)<= {'USDT','BNB'} and 'BNB' in fees
            and result.get('feeValuation')=='CURRENT_BNB_MARK'
            and isinstance(marks,dict) and decimal(marks.get('BNB')) is not None
            and decimal(marks['BNB'])>0))
    complete=(session['status']=='DONE' and bought is not None and bought>0 and bought==sold
              and bought==decimal(session.get('sell_quantity')) and net is not None and gross is not None
              and valuation_valid and session.get('buy_count')==1
              and str(result.get('buyOrderId') or '')==str(session.get('buy_order_id') or '')
              and bool(session.get('buy_order_id'))
              and str(result.get('sellOrderId') or '')==str(session.get('sell_order_id') or '')
              and bool(session.get('sell_order_id')))
    status='COMPLETE' if complete else 'PENDING'
    if session['status'] in {'STOPPED','DONE','BLOCKED'} and not complete:
        status='UNKNOWN' if bought is None or bought>0 else 'NO_FILL'
    remaining=format(bought-sold,'f') if bought is not None and sold is not None and 0<=sold<=bought else None
    if session['status']=='STOPPED' and bought and decimal(obs.get('positionQuantity'))==0:
        status='EXTERNAL_CLOSE_UNCONFIRMED';remaining=None
    timestamp=result.get('closedAtMs')
    verified_buy=(session.get('buy_count')==1 and bool(session.get('buy_order_id'))
                  and str(obs.get('buyOrderId') or '')==str(session['buy_order_id']))
    verified_sell=(bool(session.get('sell_order_id'))
                   and str(obs.get('sellOrderId') or '')==str(session['sell_order_id']))
    buy_price=obs.get('buyPrice') if verified_buy and decimal(obs.get('buyPrice')) is not None else None
    sell_price=obs.get('sellPrice') if verified_sell and decimal(obs.get('sellPrice')) is not None else None
    observed_executions={'buy':obs.get('buyExecutions',[]) if verified_buy else [],
                         'sell':obs.get('sellExecutions',[]) if verified_sell else []}
    config=session.get('config') if isinstance(session.get('config'),dict) else {}
    def planned(value):
        parsed=decimal(value)
        return format(parsed,'f') if parsed is not None and parsed>0 else None
    fallback=session['updated_at'] if session['status'] in {'DONE','STOPPED'} else session['created_at']
    return dict(pairId=str(session['id']),accountId=str(session['exchange_connection_id']),
        accountTitle=session['account_title'],exchange=session['exchange'],symbol=session['symbol'],
        runId=str(session['run_id']),cycleNumber=session['cycle_number'],cycleGeneration=str(session['cycle_generation']),
        status=status,workflowStatus=session['status'],message=session['message'],
        cancelRequested=session.get('cancel_requested',False),
        restoredIntoGridId=obs.get('restoredIntoGridId'),
        closedAt=timestamp or int(fallback.timestamp()*1000),
        timeBasis='NATIVE_EXECUTIONS' if timestamp else 'JOURNAL_TIMESTAMP',
        buyOrderId=str(session.get('buy_order_id') or '') or None,
        sellOrderId=str(session.get('sell_order_id') or '') or None,
        acquiredQuantity=format(bought,'f') if bought is not None else None,
        soldQuantity=format(sold,'f') if sold is not None else None,remainingQuantity=remaining,
        buyPrice=result.get('buyPrice') or buy_price,sellPrice=result.get('sellPrice') or sell_price,
        requestedBuyPrice=planned(config.get('buyPrice')),requestedSellPrice=planned(config.get('sellPrice')),
        requestedQuantity=planned(config.get('quantity')),
        buyLimitPrice=planned(session.get('buy_limit_price')) if session.get('buy_count')==1 else None,
        sellLimitPrice=planned(session.get('sell_price')),
        pairGrossUsdt=format(gross,'f') if complete else None,
        pairNetBeforeFundingUsdt=format(net,'f') if complete else None,
        feeByAsset=fees if fee_valid else None,feeValuation=result.get('feeValuation'),
        feeMarks=result.get('feeMarks'),feeValuedAtMs=result.get('feeValuedAtMs'),fundingUsdt=None,
        nativeRealizedPnlUsdt=result.get('nativeRealizedPnlUsdt'),
        executions=result.get('executions') or (observed_executions if any(observed_executions.values()) else None),observation=obs,
        wholePositionNetUsdt=None,wholePositionStatus='FULL_CYCLE_ACCOUNTING_REQUIRED')


def history(database, user_id, account_id):
    with database.connect() as c:
        rows=c.execute("""SELECT l.*,r.exchange_connection_id,a.title AS account_title,a.exchange,
            (SELECT count(*) FROM grid_orders b WHERE b.extra_buy_batch_id=l.batch_id) AS buy_count,
            (SELECT b.exchange_order_id FROM grid_orders b WHERE b.extra_buy_batch_id=l.batch_id
                ORDER BY b.created_at,b.id LIMIT 1) AS buy_order_id,
            (SELECT b.price FROM grid_orders b WHERE b.extra_buy_batch_id=l.batch_id
                ORDER BY b.created_at,b.id LIMIT 1) AS buy_limit_price
            FROM grid_lifebuoys l JOIN grid_runs r ON r.id=l.run_id
            JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=r.user_id
            WHERE r.user_id=%s AND r.exchange_connection_id=%s AND l.status<>'QUOTED'
            ORDER BY l.created_at DESC,l.id""",(user_id,account_id)).fetchall()
    return [report_row(row) for row in rows]
