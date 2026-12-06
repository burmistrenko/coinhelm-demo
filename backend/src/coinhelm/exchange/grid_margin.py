"""Exchange-specific collateral and maintenance-tier evidence for Grid.

Never sends orders or margin. Bybit effective collateral is an explicitly
inferred risk-model input, not a Binance wallet or a spendable cash balance.
"""
import time
from decimal import Decimal, InvalidOperation

from .bybit import account_margin_mode
from ..grid_position_risk import collateral_at_liquidation, position_direction


def number(value):
    try:
        result=Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError('The exchange did not confirm numeric margin parameters. Calculation is stopped until the data is confirmed.') from exc
    if not result.is_finite() or result<0:
        raise ValueError('The exchange did not confirm margin parameters.')
    return result


def long_grid_maintenance_tiers(client, symbol, instrument):
    if client.exchange == 'BINANCE':
        return instrument['leverageBrackets']
    if client.exchange != 'BYBIT':
        raise ValueError('The exchange did not confirm maintenance margin tiers.')
    tiers = []
    floor = Decimal(0)
    for row in sorted(client.risk_limits(symbol)['list'], key=lambda item: number(item['riskLimitValue'])):
        cap = number(row['riskLimitValue'])
        rate = number(row['maintenanceMargin'])
        if cap <= floor or not 0 < rate < 1:
            raise ValueError('Bybit returned invalid risk tiers.')
        tiers.append({'notionalFloor': floor, 'notionalCap': cap, 'maintMarginRatio': rate,
                      'initialLeverage': row['maxLeverage']})
        floor = cap
    return tiers


def risk_facts(client, symbol, position, instrument, taker):
    exchange=client.exchange
    if exchange=='BINANCE':
        return dict(exchange=exchange,collateral=position['isolatedWallet'],marginMultiplier='1',
                    balance=position['isolatedWallet'],balanceLabel='Isolated wallet',
                    brackets=instrument['leverageBrackets'],currentBrackets=instrument['leverageBrackets'],
                    identity={k:str(position.get(k)) for k in ('size','avgPrice','isolatedWallet','leverage')})
    if exchange!='BYBIT':
        raise ValueError('Unknown margin adapter.')
    if account_margin_mode(client.account_info())!='ISOLATED_MARGIN':
        raise ValueError('Margin calculation requires Isolated mode.')
    if (position.get('positionStatus')!='Normal' or position.get('isReduceOnly') is True
            or not str(symbol).endswith('USDT') or str(position.get('positionIdx'))!='0'):
        raise ValueError('Margin calculation requires a regular one-way USDT position without exchange restrictions.')
    rows=[dict(row) for row in client.risk_limits(symbol)['list']]
    selected=[r for r in rows if str(r['id'])==str(position.get('riskId'))]
    if len(selected)!=1 or number(selected[0]['riskLimitValue'])!=number(position.get('riskLimitValue')):
        raise ValueError('Bybit did not confirm the current position risk tier.')
    current=selected[0]
    brackets=[];floor=Decimal(0)
    for row in sorted(rows,key=lambda r:number(r['riskLimitValue'])):
        cap=number(row['riskLimitValue']);rate=number(row['maintenanceMargin'])
        raw=row.get('mmDeduction')
        if raw == '' and floor == 0 and str(row.get('isLowestRisk')) == '1' and sum(str(r.get('isLowestRisk')) == '1' for r in rows) == 1:
            # Bybit tiered-MM rule: the confirmed lowest tier has no prior-tier deduction.
            # The V5 example represents this exact value as an empty string.
            row['mmDeduction']='0'
            row['deductionBasis']='BYBIT_LOWEST_TIER_RULE'
        try:
            deduction=number(row.get('mmDeduction'))
        except ValueError as exc:
            raise ValueError(f'Bybit did not confirm the maintenance margin deduction for {symbol}, risk tier {row.get("id")}. Additional capital cannot be calculated safely. New buys are blocked.') from exc
        if cap<=floor or not 0<rate<1:
            raise ValueError('Bybit returned invalid risk tiers.')
        brackets.append(dict(notionalFloor=str(floor),notionalCap=str(cap),maintMarginRatio=str(rate),
                             cum=str(deduction),initialLeverage=str(row['maxLeverage'])))
        floor=cap
    q,avg,liq=map(number,(position['size'],position['avgPrice'],position['liqPrice']))
    rate,deduction=number(current['maintenanceMargin']),number(current['mmDeduction'])
    mark=number(position['markPrice']);tick=number(instrument['priceFilter']['tickSize'])
    mm=number(position['positionMM'])
    # Bybit positionMM includes a native close-fee reserve. Demo's explicit
    # trading tariff is not evidence of the exchange's margin-reservation rate.
    base_mm=max(Decimal(0),q*mark*rate-deduction)
    close_reserve=mm-base_mm
    if (min(q,avg,mark,tick)<=0 or close_reserve < -q*tick
            or close_reserve>=q*min(avg,mark)
            or (position.get('positionMMByMp') not in (None,'')
                and abs(number(position['positionMMByMp'])-mm)>q*tick)):
        raise ValueError('Bybit maintenance margin does not match the native risk tier.')
    close_reserve=max(Decimal(0),close_reserve)
    # A risk-only observed reserve, never an actual execution commission.
    reserve_rate=close_reserve/(q*min(avg,mark))
    direction = position_direction(position['side'])
    leverage=number(position['leverage'])
    if leverage<=0:raise ValueError('Bybit did not confirm leverage.')
    reservation_equivalent=close_reserve/(q*avg*(1-Decimal(direction)/leverage))
    if not 0<=reservation_equivalent<1:raise ValueError('Bybit did not confirm the closing reserve.')
    collateral=collateral_at_liquidation(q,q*avg,liq,rate,deduction,direction=direction)
    if q<=0 or collateral<0 or not 0<=taker<1 or number(position['positionIM'])<=0:
        raise ValueError('Bybit did not confirm collateral and liquidation.')
    # Anchor to native liquidation; never claim independent model validation.
    return dict(exchange=exchange,collateral=str(collateral),marginMultiplier=str(1/(1-direction*reservation_equivalent)),
                balance=position['positionIM'],balanceLabel='Bybit position margin (positionIM)',
                brackets=brackets,currentBrackets=[dict(notionalFloor='0',notionalCap=str(floor),
                    maintMarginRatio=str(rate),cum=str(deduction),initialLeverage=current['maxLeverage'])],
                riskId=str(current['id']),rate=str(rate),deduction=str(deduction),direction=direction,
                nativeMaintenanceUsdt=str(base_mm),nativeCloseReserveUsdt=str(close_reserve),
                marginCloseReserveRate=str(reserve_rate),marginReserveBasis='NATIVE_POSITION_MM_COMPONENT',
                deductionBasis=current.get('deductionBasis','NATIVE_RISK_LIMIT'),
                identity={k:str(position.get(k)) for k in ('size','avgPrice','leverage','riskId','updatedTime','seq','liqPrice')})


def current_collateral(position, risk):
    if risk['exchange']=='BINANCE':
        return number(position['isolatedWallet'])
    if str(position.get('riskId'))!=risk['riskId']:
        raise ValueError('Bybit risk tier changed; a new calculation is required.')
    q,avg,liq=map(number,(position['size'],position['avgPrice'],position['liqPrice']))
    return collateral_at_liquidation(q,q*avg,liq,number(risk['rate']),number(risk['deduction']),
                                     direction=risk.get('direction',1))


def reduction_multiplier(exchange, taker, direction):
    return 1/(1-direction*taker) if exchange=='BYBIT' else Decimal(1)


def initial_margin_scenario(exchange, entry, adverse_mark, leverage):
    """Per-unit base for a hypothetical fresh isolated position, without top-ups."""
    if exchange == 'BINANCE':
        # USDⓈ-M initial margin uses Mark; cap it at entry for the stress case.
        return min(entry, adverse_mark) / leverage
    if exchange == 'BYBIT':
        # The USDT isolated liquidation formula credits entry / leverage.
        return entry / leverage
    raise ValueError('The exchange did not confirm the initial margin model after the reversal.')


def stable(position, risk):
    return all(str(position.get(k))==v for k,v in risk['identity'].items())


def projection_brackets(risk, max_notional):
    if risk['exchange']=='BINANCE':
        return risk['brackets']
    # Bybit considers active orders in risk tiers: bound every tier reachable
    # at the path's maximum notional and the currently assigned tier. Future
    # deductions and the fee amplification of a top-up are not credited.
    rate=max([number(risk['rate'])]+[number(t['maintMarginRatio'])
        for t in risk['brackets'] if number(t['notionalFloor'])<=max_notional])
    rate+=number(risk.get('marginCloseReserveRate','0'))
    if not 0<rate<1:raise ValueError('Bybit did not confirm the allowed margin reserve.')
    return [dict(notionalFloor='0',notionalCap=risk['brackets'][-1]['notionalCap'],
                 maintMarginRatio=str(rate),cum='0')]


def confirmed_addition(client, symbol, batch):
    quote=batch['quote'];amount=number(quote['marginUsdt'])
    if not amount:return True
    if batch['status']!='MARGIN_ACCEPTED':return False
    positions=client.position(symbol)['list']
    p=next((p for p in positions if p['symbol']==symbol),{})
    changed=(number(p.get('size',0))!=number(quote['size']) or number(p.get('avgPrice',0))!=number(quote['average']))
    if client.exchange=='BINANCE':
        history=client.position_margin_history_window(symbol,start_ms=batch['margin_sent_ms'],end_ms=int(time.time()*1000))
        matches=[r for r in history.get('list',[]) if r.get('deltaType')=='USER_ADJUST'
                 and int(r.get('type',0))==1 and r.get('asset')=='USDT' and r.get('symbol')==symbol
                 and r.get('positionSide')=='BOTH' and int(r.get('time',0))>=batch['margin_sent_ms']
                 and number(r['amount'])==amount]
        return (history.get('historyComplete') is True and len(matches)==1
                and (changed or number(p.get('isolatedWallet'))>=number(quote['risk']['collateral'])+amount))
    response=batch.get('margin_response') or {}
    risk=quote['risk']
    if (response.get('symbol')!=symbol or str(response.get('positionIdx'))!='0'
            or str(response.get('riskId'))!=risk['riskId']
            or number(response.get('size',0))!=number(quote['size'])
            or number(response.get('avgPrice',0))!=number(quote['average'])
            or number(response.get('leverage'))!=number(risk['identity']['leverage'])
            or not response.get('updatedTime') or not response.get('liqPrice')
            or number(response.get('positionIM',0))<=0):
        return False
    minimum=number(risk['collateral'])+amount*number(risk['marginMultiplier'])-number(quote['size'])*number(quote['tick'])
    if current_collateral(response,risk)<minimum:return False
    if changed:return True  # shared pre-order inventory check will abort.
    return (int(p.get('updatedTime',0))>=int(response['updatedTime'])
            and current_collateral(p,risk)>=minimum)


def proven_zero_liquidation(position):
    """Native Binance isolated LONG zero, backed by its full entry cost.

    Missing liquidation values or a synthetic Bybit reservation wallet are not
    equivalent evidence. The projection still verifies native maintenance tiers.
    """
    try:
        return (position.get('positionSide')=='BOTH'
                and position.get('marginMode')=='ISOLATED_MARGIN'
                and position.get('side')=='Buy' and str(position.get('positionIdx'))=='0'
                and number(position.get('liqPrice'))==0
                and number(position.get('size'))>0 and number(position.get('avgPrice'))>0
                and number(position.get('markPrice'))>0
                and number(position.get('isolatedWallet'))>=number(position['size'])*number(position['avgPrice']))
    except (ValueError,KeyError,TypeError):
        return False


def reduce_collateral(client, symbol, amount):
    """Native exchange writes; no client retry or synthetic acknowledgement."""
    if client.exchange=='BINANCE':return client.reduce_margin(symbol,amount)
    if client.exchange=='BYBIT':return client.add_margin(symbol,str(-number(amount)))
    raise ValueError('The exchange does not support a confirmed margin return.')


def confirmed_reduction(client, symbol, row):
    amount=number(row['amount_usdt'])
    if client.exchange=='BINANCE':
        history=client.position_margin_history_window(symbol,start_ms=row['sent_ms'],end_ms=int(time.time()*1000))
        matches=[r for r in history.get('list',[]) if r.get('symbol')==symbol and r.get('asset')=='USDT'
          and r.get('positionSide')=='BOTH' and r.get('deltaType')=='USER_ADJUST' and int(r.get('type',0))==2
          and int(r['time'])>=row['sent_ms'] and Decimal(str(r['amount']))==-amount]
        if history.get('historyComplete') is not True or len(matches)!=1:return None
        return dict(time=int(matches[0]['time']),amount=str(-amount),basis='NATIVE_MARGIN_HISTORY')
    if client.exchange!='BYBIT':return None
    response=row.get('response') or {}
    proof=row['proof']['preflight'];risk=proof['risk'];inv=proof['inventory']
    direction = risk.get('direction',1)
    if (response.get('symbol')!=symbol or str(response.get('positionIdx'))!='0'
        or (response.get('side') not in (None,'') and position_direction(response['side'])!=direction)
        or number(response.get('size',0))!=number(inv['size'])
        or number(response.get('avgPrice',0))!=number(inv['average'])
        or number(response.get('leverage',0))!=number(inv['leverage'])
        or str(response.get('riskId'))!=risk['riskId'] or not response.get('updatedTime')
        or not response.get('liqPrice')):return None
    collateral=current_collateral(response,risk)
    tick=number(proof['tick'])*number(inv['size'])
    debit=amount*reduction_multiplier('BYBIT',number(proof['taker']),direction)
    lower=number(risk['collateral'])-max(debit,amount)-tick
    upper=number(risk['collateral'])-min(debit,amount)+tick
    if not lower<=collateral<=upper:return None
    p=next((p for p in client.position(symbol)['list'] if p['symbol']==symbol),{})
    if int(p.get('updatedTime',0))<int(response['updatedTime']):return None
    return dict(time=int(response['updatedTime']),amount=str(-amount),basis='NATIVE_REDUCTION_RESPONSE')


BINANCE_REMOVABLE_SOURCE = 'https://www.binance.com/en/support/faq/detail/360038447311'
_NATIVE_FACT_ERROR = 'The exchange did not confirm numeric margin parameters. Calculation is stopped until the data is confirmed.'


def _native_fact(position, key, *, signed=False):
    """One native field, never defaulted: missing/null/empty/non-finite blocks."""
    value = position.get(key)
    if value is None or isinstance(value, bool) or str(value).strip() == '':
        raise ValueError(_NATIVE_FACT_ERROR)
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(_NATIVE_FACT_ERROR) from exc
    if not result.is_finite() or (not signed and result < 0):
        raise ValueError(_NATIVE_FACT_ERROR)
    return result


def manual_return_capacity(exchange, position):
    """Native removable isolated collateral for a VERIFIED DEMO manual return only.

    Binance USD-M (official FAQ 360038447311): max removable =
    max(0, min(isolatedWallet - maintMargin, isolatedWallet + unrealizedPnL - positionInitialMargin)),
    read from the same native positionRisk row. No field is derived from leverage/average and
    none is replaced by zero. Bybit has its own native reduction model (risk_facts and
    reduction_multiplier) and gets no Binance-equivalent cap: None.
    """
    if exchange == 'BYBIT':
        return None
    if exchange != 'BINANCE':
        raise ValueError('Unknown margin adapter.')
    wallet = _native_fact(position, 'isolatedWallet')
    maintenance = _native_fact(position, 'maintMargin')
    initial = _native_fact(position, 'positionInitialMargin')
    keys = [key for key in ('unrealisedPnl', 'unRealizedProfit') if key in position]
    if not keys:
        raise ValueError(_NATIVE_FACT_ERROR)
    values = {_native_fact(position, key, signed=True) for key in keys}
    if len(values) != 1:
        raise ValueError(_NATIVE_FACT_ERROR)  # two native PnL spellings disagree: ambiguous
    pnl = values.pop()
    # An explicitly present finite native 0 (MM or IM) is a native fact, used as-is in the official
    # formula; no extra admission threshold. Negative/missing/non-finite/ambiguous already blocked above.
    maintenance_bound = wallet - maintenance
    initial_bound = wallet + pnl - initial
    return dict(basis='BINANCE_USDM_ISOLATED_MAX_REMOVABLE', source=BINANCE_REMOVABLE_SOURCE,
                isolatedWallet=str(wallet), maintMargin=str(maintenance), unrealizedPnl=str(pnl),
                positionInitialMargin=str(initial), walletMinusMaintenanceUsdt=str(maintenance_bound),
                walletPlusPnlMinusInitialUsdt=str(initial_bound),
                removableUsdt=str(max(Decimal(0), min(maintenance_bound, initial_bound))))


def neutral_margin_collateral(exchange, position):
    """Read the native confirmation field for a Neutral margin transfer."""
    fields = {'BYBIT': 'positionIM', 'BINANCE': 'isolatedWallet'}
    field = fields.get(exchange)
    if field is None or position.get(field) in (None, ''):
        raise ValueError('The exchange did not confirm the native position collateral.')
    return number(position[field])


def addition_capacity(exchange, position, instrument):
    """Native Bybit PM<=PV bound; no fabricated Binance equivalent.

    Keep a native price tick below the observed value for the pre-send check.
    This bounds only extra collateral, not spendable account funds.
    """
    if exchange=='BINANCE':return None
    if exchange!='BYBIT':raise ValueError('Collateral limit adapter is not confirmed.')
    qty=number(position['size']);mark=number(position['markPrice']);avg=number(position['avgPrice'])
    value=number(position['positionValue']);tick=number(instrument['priceFilter']['tickSize'])
    if min(qty,mark,avg,value,tick)<=0 or abs(value-qty*mark)>qty*tick:
        raise ValueError('Bybit did not confirm the position value for the collateral limit.')
    return max(Decimal(0),min(value,qty*avg)-number(position['positionIM'])-qty*tick)
