"""Binance -4130 replacement: keep a verified old-price quantity bridge.

Native conditional close-all orders cannot be amended with the LIMIT amend
endpoint. Every mutation below is a one-shot send; uncertain outcomes leave
already confirmed protection in place for native reconciliation.
"""
import hashlib
import time


def replace_with_bridge(client,symbol,close_side,kind,params,owned,all_algos):
    from .binance_futures import BinanceFuturesError, _decimal, _rows
    def fail(message):raise BinanceFuturesError(message,rejected=True)
    def query(lookup, *, terminal=False):
        # Reuse the ordinary protection read window for missing or stale status.
        # A read never authorizes a duplicate POST/DELETE.
        for attempt in range(5):
            try:
                from .binance_futures import fresh_reads
                with fresh_reads(client):
                    row = client._get('/fapi/v1/algoOrder',lookup)
                if not terminal or row.get('algoStatus') != 'NEW' or attempt == 4:
                    return row
            except BinanceFuturesError as exc:
                if exc.ret_code != -2013 or attempt == 4:
                    raise
            time.sleep(0.2)
    prefix='chbsl' if kind=='STOP_MARKET' else 'chbtp'
    full=[r for r in owned if r.get('closePosition') is True]
    conflicts=[r for r in all_algos if r.get('symbol')==symbol and r.get('side')==close_side
               and r.get('positionSide')=='BOTH' and r.get('orderType')==kind and r.get('closePosition') is True]
    if len(full)!=1 or len(conflicts)!=1 or str(full[0].get('algoId'))!=str(conflicts[0].get('algoId')):
        fail('TP/SL conflict: there is no single confirmed shared CoinHelm order. Existing protection is not removed.')
    old=full[0]
    def verify(row,link,trigger,quantity=None):
        common=(row.get('algoStatus')=='NEW' and row.get('symbol')==symbol and row.get('side')==close_side
                and row.get('positionSide')=='BOTH' and row.get('orderType')==kind
                and row.get('clientAlgoId')==link and row.get('workingType')==old.get('workingType')
                and _decimal(row.get('triggerPrice','0'))==_decimal(trigger))
        shape=(row.get('closePosition') is True if quantity is None else
               row.get('closePosition') is False and row.get('reduceOnly') is True
               and _decimal(row.get('quantity','0'))==quantity and row.get('timeInForce')=='GTC')
        if not common or not shape:fail('The exchange did not confirm the exact protection for TP/SL replacement. Confirmed orders are kept.')
        return row
    if old.get('workingType') not in {'CONTRACT_PRICE','MARK_PRICE'} or _decimal(old.get('triggerPrice','0'))<=0:
        fail('The trigger price or type of the previous protection is not confirmed.')
    verify(query({'algoId':old['algoId']}),old['clientAlgoId'],old['triggerPrice'])
    def quantity():
        rows=[p for p in _rows(client._get('/fapi/v3/positionRisk',{'symbol':symbol}))
              if p.get('symbol')==symbol and p.get('positionSide')=='BOTH' and _decimal(p['positionAmt'])!=0]
        if len(rows)!=1 or ((_decimal(rows[0]['positionAmt'])>0)!=(close_side=='SELL')):
            fail('The open position changed; protection replacement is stopped.')
        return abs(_decimal(rows[0]['positionAmt']))
    entry_side='BUY' if close_side=='SELL' else 'SELL'
    pending=_rows(client._get('/fapi/v1/openOrders',{'symbol':symbol}))+client._algos(symbol)
    if any(r.get('symbol')==symbol and r.get('side')==entry_side
           and r.get('reduceOnly') is not True and r.get('closePosition') is not True for r in pending):
        fail('To replace TP/SL safely, first pause BUY and wait for entry orders to be cancelled. The previous protection is kept.')
    qty=quantity()
    key=f"{symbol}:{close_side}:{kind}:{old['algoId']}:{old['triggerPrice']}:{qty.normalize()}"
    link=prefix+hashlib.sha256(key.encode()).hexdigest()[:27]
    bridges=[r for r in owned if r.get('clientAlgoId','').startswith(prefix)]
    if len(bridges)>1:
        fail('The previous backup protection requires reconciliation. The new TP/SL replacement was not sent.')
    bridge=bridges[0] if bridges else None
    if bridge is not None:
        # A supervisor may have restored the same full TP with a different native
        # id. Reuse only one owned bridge and verify every coverage fact below.
        link=bridge['clientAlgoId']
    if bridge is None:
        bridge=client._write('POST','/fapi/v1/algoOrder',dict(algoType='CONDITIONAL',symbol=symbol,
            side=close_side,positionSide='BOTH',type=kind,triggerPrice=old['triggerPrice'],
            quantity=format(qty.normalize(),'f'),reduceOnly='true',timeInForce='GTC',
            workingType=old['workingType'],clientAlgoId=link))
    lookup={'algoId':bridge['algoId']} if bridge.get('algoId') else {'clientAlgoId':link}
    bridge=verify(query(lookup),link,old['triggerPrice'],qty)
    if quantity()>qty:
        verify(query({'algoId':old['algoId']}),old['clientAlgoId'],old['triggerPrice'])
        client._write('DELETE','/fapi/v1/algoOrder',{'algoId':bridge['algoId']})
        fail('Size increased; the previous shared TP/SL is kept, a new calculation is required.')
    # Re-read the exact old identity immediately before its single cancellation.
    verify(query({'algoId':old['algoId']}),old['clientAlgoId'],old['triggerPrice'])
    client._write('DELETE','/fapi/v1/algoOrder',{'algoId':old['algoId']})
    terminal=query({'algoId':old['algoId']},terminal=True)
    if (str(terminal.get('algoId'))!=str(old['algoId']) or terminal.get('clientAlgoId')!=old['clientAlgoId']
        or terminal.get('algoStatus') not in {'CANCELED','CANCELLED'}):
        fail('Removal of the previous shared TP/SL is not yet confirmed. Backup protection is kept; nothing is resent.')
    verify(query({'algoId':bridge['algoId']}),link,old['triggerPrice'],qty)
    quantity()  # Same position direction; restore close-all even if new fills increased size.
    created=client._write('POST','/fapi/v1/algoOrder',params)
    return created,old['algoId'],bridge
