"""Read-only native liquidation proof adapted to signed Grid journals."""
from decimal import Decimal as D
from datetime import datetime,timezone
from psycopg.types.json import Jsonb
from .grid_cycle_economics import _executions,READ_ERRORS
from .grid_ledger import Scope,LedgerError,number
from .grid_liquidation import liquidation_candidates


def proof(client,run,orders):
    from .grid_neutral import native_position
    expected=sum((o['executed_quantity']*(1 if o['side']=='Buy' else -1) for o in orders),D(0))
    if not expected:return None
    p,q=native_position(client,run['symbol'])
    if q or client.neutral_open_orders(run['symbol']).get('list')!=[]:return None
    if not callable(getattr(client,'liquidation_orders',None)):
        raise LedgerError('The adapter did not confirm the source of the external closure; the new entry is blocked.')
    start=int(run['created_at'].timestamp()*1000)
    history=client.liquidation_orders(run['symbol'],start_ms=start)
    if history.get('historyComplete') is not True:raise LedgerError('The history of liquidations is incomplete.')
    exchange=run['exchange'];rows=liquidation_candidates(history['list'],run['symbol'],start,exchange=exchange,closing_side='Sell' if expected>0 else 'Buy')
    if not rows:return None
    if sum((number(r['cumExecQty'],'liquidation') for r in rows),D(0))!=abs(expected):
        raise LedgerError('The volume of liquidation does not coincide with the remainder of this grid.')
    end=max(int(r['updatedTime']) for r in rows)
    if end>client._clock_ms():raise LedgerError('The liquidation timestamp is later than the exchange snapshot cutoff.')
    scope=Scope(exchange,str(run['exchange_connection_id']),str(run['id']),run['symbol'],run['short_cycle_number'])
    executions=client.execution_history_window(run['symbol'],start_ms=start,end_ms=end)
    external={str(r['orderId']) for r in rows}
    native={**executions,'list':[r for r in executions['list'] if str(r.get('orderId')) not in external]}
    fills,_=_executions(scope,orders,native,start,end)
    if sum((f.quantity if f.side=='BUY' else -f.quantity for f in fills.values()),D(0))!=expected:
        raise LedgerError('The fills do not confirm the original quantity of the liquidated grid.')
    if client.neutral_open_orders(run['symbol']).get('list')!=[] or native_position(client,run['symbol'])[1]!=0:
        raise LedgerError('The position or orders changed during the liquidation reconciliation.')
    qty=abs(expected);value=sum((number(r['cumExecValue'],'liquidation cost') for r in rows),D(0))
    if value<=0:raise LedgerError('The exchange has not confirmed the cost of executing the liquidation.')
    # Native closedPnl is kept separate from Grid cash accounting. BustTrade is
    # never rewritten as a normal Trade with inferred execution fees.
    pnls=client.closed_pnl_for_symbol(run['symbol']).get('list') or []
    matched=[]
    for r in rows:
        exact=[v for v in pnls if str(v.get('orderId'))==str(r['orderId']) and v.get('symbol')==run['symbol']]
        if len(exact)==1 and number(exact[0].get('qty'),'quantity in the PnL record')==number(r['cumExecQty'],'volume') and exact[0].get('closedPnl') not in (None,''):
            matched.append(number(exact[0]['closedPnl'],'exchange PnL'))
    return dict(reason='LIQUIDATION',source='EXCHANGE_NATIVE',closedAtMs=end,quantity=str(qty),averagePrice=str(value/qty),
                nativeClosedPnlUsdt=str(sum(matched,D(0))) if len(matched)==len(rows) else None,
                liquidationOrders=rows,gridQuantityBeforeExternalClose=str(expected),nativePosition=p)


def reconcile(worker,client,run,orders,data):
    if number(data['signedQuantity'],'position') or number(data['expectedQuantity'],'activity log')==0:return False
    try:fact=proof(client,run,orders)
    except READ_ERRORS as exc:
        with worker.database.connect() as db:
            db.execute('UPDATE neutral_grid_runs SET error_text=%s WHERE id=%s',
                (f'The exchange shows a zero position; external closure requires reconciliation: {exc}',run['id']))
        return True
    if not fact:return False
    from .grid_neutral import journal
    snapshot={**data,'position':fact['nativePosition'],'signedQuantity':'0','expectedQuantity':'0',
              'externalClosingQuantity':str(-D(fact['gridQuantityBeforeExternalClose'])),
              'gridQuantityBeforeExternalClose':fact['gridQuantityBeforeExternalClose'],
              'reconciliation':'LIQUIDATION_CONFIRMED','liquidation':fact,'observedAt':client._clock_ms()}
    stamp=datetime.fromtimestamp(fact['closedAtMs']/1000,timezone.utc)
    with worker.database.connect() as db:
        changed=db.execute("""UPDATE neutral_grid_runs SET status='STOPPED',protection_trigger=%s,snapshot=%s,
            short_restart_requested=false,short_stop_after_cycle=true,stop_when_flat=false,
            short_cycle_closed_at=%s,error_text=NULL,updated_at=now() WHERE id=%s AND status<>'STOPPED' RETURNING id""",
            (Jsonb(fact),Jsonb(snapshot),stamp,run['id'])).fetchone()
        if changed:journal(db,run['id'],'NATIVE_LIQUIDATION_CONFIRMED',fact)
    return True
