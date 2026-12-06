"""One-time, user-selected bridge back to eight ordinary Neutral slots."""
from decimal import Decimal as D
from .grid_neutral_inventory import KEY,meta


def source_cost(database,client,run,order):
    from .grid_ledger import Scope
    from .grid_cycle_economics import _executions
    from .exchange.grid_economics import grid_execution_fees
    refs=meta(order)['sources'];ids={str(v['executionId']) for v in refs}
    with database.connect() as db:
        sources=db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s ORDER BY created_at',(run['id'],)).fetchall()
    scope=Scope(run['exchange'],str(run['exchange_connection_id']),str(run['id']),run['symbol'],run['short_cycle_number'])
    start=int(run['created_at'].timestamp()*1000);end=client._clock_ms()
    history=client.execution_history_window(run['symbol'],start_ms=start,end_ms=end)
    source_orders={str(v['orderId']) for v in history['list'] if str(v.get('id') if run['exchange']=='BINANCE' else v.get('execId')) in ids}
    sources=[v for v in sources if str(v.get('exchange_order_id')) in source_orders]
    own_history={**history,'list':[v for v in history['list'] if str(v.get('orderId')) in source_orders]}
    fills,raw=_executions(scope,sources,own_history,start,end)
    own={k:v for k,v in fills.items() if k in ids}
    if set(own)!=ids:raise ValueError('No confirmed opening fill for the Grid pair.')
    own_raw=[v for v in raw if str(v.get('id') if run['exchange']=='BINANCE' else v.get('execId')) in ids]
    _,_,marks=grid_execution_fees(scope,client,own,own_raw)
    qty=D(0);quote=D(0);fees=D(0)
    for ref in refs:
        f=own[str(ref['executionId'])];part=D(ref['quantity'])
        if not 0<part<=f.quantity or f.side==order['side'].upper():raise ValueError('The opening order quantity is not fully confirmed.')
        qty+=part;quote+=f.quote_quantity*part/f.quantity
        paid=f.fee if f.fee_asset=='USDT' else f.fee*D(marks[f.fee_asset]['price'])
        fees+=paid*part/f.quantity
    if qty!=D(order['quantity']):raise ValueError('The opening order quantity is not fully confirmed.')
    return quote/qty,fees


def guard(worker,client,run,order):
    from .grid_neutral import native_position,NeutralFundsPending
    p,q=native_position(client,run['symbol'])
    if not q or (order['side']=='Sell')!=(q>0):raise NeutralFundsPending('Neutral close is waiting for its position side.')
    opened=client.neutral_open_orders(run['symbol'])['list']
    reserved=sum((D(v.get('leavesQty',v['qty'])) for v in opened if v.get('reduceOnly') and v['side']==order['side']),D(0))
    if reserved+D(order['quantity'])>abs(q):raise NeutralFundsPending('Neutral closing quantity exceeds actual remaining inventory.')
