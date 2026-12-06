"""Explicit entry sizing, independent of directional closing-price strategy."""
from decimal import Decimal

FULL = 'FULL'
GRADUAL = 'GRADUAL'


def settings(value):
    value = value.get('geometry_parameters') or value.get('geometryParameters') or value.get('config') or value
    return {k: value.get(k, default) for k, default in (
        ('positionBuildMode', FULL), ('positionBuildStart', 'FLAT'), ('initialPositionCells', None))}


def gradual(value):
    return settings(value)['positionBuildMode'] == GRADUAL


def starting_cells(value, full_cells):
    config = settings(value)
    if config['positionBuildMode'] == FULL:
        return full_cells
    if config['positionBuildMode'] != GRADUAL or config['positionBuildStart'] not in {'FLAT', 'SEEDED'}:
        raise ValueError('Select the building mode and initial-position option.')
    if config['positionBuildStart'] == 'FLAT':
        return 0
    count = config['initialPositionCells']
    if type(count) is not int or not 1 <= count <= full_cells:
        raise ValueError(f'The initial quantity must cover from 1 to {full_cells} cells.')
    return count


def full_risk_plan(plan):
    """Retain original conservative lot sizing and full-ladder reserve envelope."""
    if not gradual(plan):
        return plan
    result = dict(plan)
    short = plan.get('gridType') == 'SHORT'
    key = 'entryQuantity' if short else 'initialMarketQty'
    full = plan.get('fullEntryQuantity') if short else plan.get('fullInitialMarketQty') or (plan.get('geometryParameters') or {}).get('fullInitialMarketQty')
    if full is None or not Decimal(str(full)).is_finite() or Decimal(str(full)) <= 0 or Decimal(str(full)) < Decimal(str(plan[key])):
        raise ValueError('The full protection scenario for the gradual Grid is unconfirmed.')
    result[key] = full
    return result


def apply_short(plan):
    if not gradual(plan) or plan.get('legacyInventoryPreserved'):
        return plan
    full = plan['entryQuantity']
    full_count = int(Decimal(full) / Decimal(plan['quantity']))
    count = starting_cells(plan, full_count)
    result = {**plan, **settings(plan), 'fullEntryQuantity': full,
        'entryQuantity': str(Decimal(plan['quantity']) * count), 'initialPositionCells': count,
        'initialPositionCapitalUsdt': str(Decimal(plan['initialPositionCapitalUsdt']) * Decimal(count) / full_count),
        'maxPositionQty': str(Decimal(plan['quantity']) * (count + plan['config']['sellCells']))}
    from .grid_short import updated_stop_risk
    tp,sl=(Decimal(str(plan['config'][key])) if plan['config'].get(key) is not None else None for key in ('takeProfitPct','stopLossPct'))
    result['plannedStopRiskUsdt'] = updated_stop_risk(result, tp, sl)
    return result


def apply_long(plan):
    if not gradual(plan) or Decimal(plan['qtyPerCell']) <= 0 or Decimal(plan['initialMarketQty']) <= 0:
        return plan
    full = plan['initialMarketQty']
    count = starting_cells(plan, int(Decimal(full) / Decimal(plan['qtyPerCell'])))
    quantity = Decimal(plan['qtyPerCell'])
    initial = quantity * count
    result = {**plan, **settings(plan), 'fullInitialMarketQty': full,
        'initialMarketQty': str(initial), 'initialPositionCells': count,
        'initialTpReserveQty': str(quantity if count else Decimal(0)),
        'initialSellCells': max(0, count - 1),
        'maximumPositionQty': str(initial + quantity * plan['buyCells']),
        'entryOrderType': plan['entryOrderType'] if count else 'NONE',
        'entryFeeEstimateUsdt': str(Decimal(plan['entryFeeEstimateUsdt']) * initial / Decimal(full)),
        'marketEntryFeeEstimateUsdt': str(Decimal(plan['marketEntryFeeEstimateUsdt']) * initial / Decimal(full)),
        'initialPositionCapitalUsdt': str(initial * Decimal(plan['centerPrice']) * (1 / Decimal(plan['leverage']) + 2 * max(Decimal(plan['makerFeeRate']), Decimal(plan['takerFeeRate']))))}
    result['geometryParameters'] = {**plan['geometryParameters'], 'fullInitialMarketQty': full}
    from .multi_grid import _planned_stop_risk
    risk = _planned_stop_risk(dict(stopLossPriceDecimal=Decimal(plan['stopLossPrice']) if plan.get('stopLossPrice') else None,
        pricesDecimal=list(map(Decimal,plan['prices'])),buyCells=plan['buyCells'],gridCount=plan['gridCount'],
        qtyPerCellDecimal=quantity,initialMarketQtyDecimal=initial,centerPriceDecimal=Decimal(plan['centerPrice']),
        makerFeeRateDecimal=Decimal(plan['makerFeeRate']),takerFeeRateDecimal=Decimal(plan['takerFeeRate'])))
    result['plannedStopLossRiskUsdt'] = str(risk) if risk is not None else None
    return result


def flat_admission(client, *, symbol, side, quantity, price, leverage, budget, maker, taker, tick,
                   initial_reference, other_openings):
    from .multi_grid import _free_usdt
    from .exchange.grid_budget import maintenance_bound
    from .trading_budget import grid_capital, startup_edge_projection
    from .grid_auto_margin import TRIGGER_PCT
    position = client.neutral_position(symbol).get('list')
    if (not isinstance(position, list) or len(position) != 1 or Decimal(str(position[0].get('size'))) != 0
            or str(position[0].get('positionIdx')) != '0' or Decimal(str(position[0]['leverage'])) != Decimal(str(leverage))):
        raise ValueError('Gradual entry awaits a confirmed flat One-way position and leverage.')
    admission = client.neutral_admission(symbol)
    if admission.get('openingAllowed') is not True or admission.get('marginMode') != 'ISOLATED_MARGIN':
        raise ValueError('The exchange has not confirmed Isolated margin and permission to open.')
    if other_openings:
        raise ValueError('The first entry is already awaiting a fill; the next cell is waiting for the position to be established.')
    quantity, price, leverage = map(Decimal, map(str, (quantity, price, leverage)))
    maker, taker, tick = map(Decimal, map(str, (maker, taker, tick)))
    instrument = client.instrument_info(symbol)['list'][0]
    rate = maintenance_bound(client, symbol, instrument, quantity * price * (1 + TRIGGER_PCT / 100), leverage)
    startup_edge_projection(side, initial_reference, Decimal(0), price, quantity, leverage, maker, taker, tick, rate, allow_flat=True)
    required = grid_capital(price * quantity, leverage, maker, taker)
    available = _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN')
    if required > Decimal(str(budget)) or available is None or available < required:
        raise ValueError('Available USDT and the budget do not cover the first cell.')
    fresh = client.neutral_position(symbol).get('list')
    if not isinstance(fresh, list) or len(fresh) != 1 or Decimal(str(fresh[0]['size'])) != 0:
        raise ValueError('The position changed before gradual entry.')
    return True


def opening_protection(symbol, side):
    if not gradual(symbol) or side != 'Buy':
        return {}
    return dict(take_profit=str(symbol['take_profit_price']),
        stop_loss=str(symbol['stop_loss_price']) if symbol.get('stop_loss_price') is not None else None)


def long_flat_admission(worker, client, symbol, order_id, price, quantity):
    from .grid_neutral import fee_facts
    from .grid_budget_geometry import response_layout
    opened = client.open_orders_for_symbol(symbol['symbol']).get('list')
    if not isinstance(opened, list):
        raise ValueError('Open orders are unconfirmed before entry.')
    with worker.database.connect() as db:
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])).fetchall()
        levels = db.execute('SELECT price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY level_index',
            (symbol['run_id'], symbol['symbol'])).fetchall()
        run = db.execute('SELECT trading_mode FROM grid_runs WHERE id=%s', (symbol['run_id'],)).fetchone()
        other_budgets = db.execute("""SELECT s.investment_usdt FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
            WHERE r.exchange_connection_id=(SELECT exchange_connection_id FROM grid_runs WHERE id=%s)
            AND r.status IN ('STARTING','RUNNING','STOPPING') AND s.status NOT IN ('STOPPED','STOPPED_BY_SL','ERROR')
            AND NOT(s.run_id=%s AND s.symbol=%s)""",(symbol['run_id'],symbol['run_id'],symbol['symbol'])).fetchall()
    from .multi_grid import _free_usdt
    available = _free_usdt(client.wallet_balance(),'ISOLATED_MARGIN')
    other_cash = sum((Decimal(str(r['investment_usdt'])) for r in other_budgets),Decimal(0))
    if available is None or available-other_cash < Decimal(str(symbol['investment_usdt'])):
        raise ValueError('The first entry awaits available budget after reserves for other grids.')
    own = {str(o['exchange_order_id']): o for o in orders if o.get('exchange_order_id')}
    if any(str(o.get('orderId')) not in own or o.get('orderLinkId') != own[str(o['orderId'])]['order_link_id'] for o in opened):
        raise ValueError('The symbol has an unconfirmed order.')
    if any(str(o['id']) != str(order_id) and o['status'] in {'SUBMISSION_UNCERTAIN','SUBMITTING','CANCEL_REQUESTED','PARTIALLY_FILLED'} for o in orders):
        raise ValueError('First reconcile previous submissions and partial fills.')
    fee = fee_facts(client, {'symbol': symbol['symbol']}, run['trading_mode'])
    maker = max(Decimal(fee['makerFeeRate']), Decimal(str(symbol['maker_fee_rate'])))
    taker = max(Decimal(fee['takerFeeRate']), Decimal(str(symbol['taker_fee_rate'])))
    geometry = symbol['geometry_parameters']
    response_layout('Buy', price, Decimal(0), [], [dict(target=price, quantity=quantity)],
        prices=[v['price'] for v in levels], tick=symbol['tick_size'], minimum=symbol['min_net_profit_usdt'],
        maker=maker, taker=taker, tp=symbol['take_profit_price'], closing_strategy=symbol['sell_strategy'],
        pair_close_policy=geometry.get('pairClosePolicy'), step_pct=geometry['stepPct'], allow_flat=True)
    return flat_admission(client, symbol=symbol['symbol'], side='Buy', quantity=quantity, price=price,
        leverage=symbol['leverage'], budget=symbol['investment_usdt'], maker=maker, taker=taker,
        tick=symbol['tick_size'], initial_reference=symbol['center_price'], other_openings=opened)


def seed_long_openings(worker, client, symbol):
    """Recover missing initial opening intentions; existing retired identities win."""
    from .grid_geometry import buy_count
    with worker.database.connect() as db:
        levels = db.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY level_index DESC',
            (symbol['run_id'],symbol['symbol'])).fetchall()
        existing = {o['level_index'] for o in db.execute("SELECT level_index FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='CELL_BUY' AND paired_order_id IS NULL",
            (symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()}
    for level in levels:
        if level['level_index'] < buy_count(symbol) and level['level_index'] not in existing:
            worker._place_cell(client,symbol,side='Buy',level_index=level['level_index'],price=level['price'])


def start_long_flat(worker, client, symbol):
    from .multi_grid import rebase_symbol_plan
    from .grid_reserve_first import validate_fixed
    from .grid_budget_geometry import startup_projection
    from .grid_geometry import buy_count
    instrument=client.instrument_info(symbol['symbol'])['list'][0]
    book=client.orderbook(symbol['symbol'],limit=1)
    rebased=rebase_symbol_plan(symbol,average_entry=book['a'][0][0],tick_size=instrument['priceFilter']['tickSize'])
    plan=dict(symbol=symbol['symbol'],geometryParameters=symbol['geometry_parameters'],
        fullInitialMarketQty=symbol['geometry_parameters']['fullInitialMarketQty'],initialMarketQty='0',
        qtyPerCell=str(symbol['quantity_per_cell']),investmentUsdt=str(symbol['investment_usdt']),
        centerPrice=str(rebased['centerPrice']),prices=rebased['prices'],buyCells=buy_count(symbol),
        reserveFirst=symbol['reserve_first'],leverage=str(symbol['leverage']),
        makerFeeRate=str(symbol['maker_fee_rate']),takerFeeRate=str(symbol['taker_fee_rate']))
    fresh_reserve=validate_fixed(client,plan,instrument)
    if fresh_reserve!=symbol.get('reserve_first'):
        # Fresh reserve at entry replaces the quoted one.
        from psycopg.types.json import Jsonb
        with worker.database.connect() as db:
            db.execute('UPDATE grid_run_symbols SET reserve_first=%s WHERE run_id=%s AND symbol=%s',
                       (Jsonb(fresh_reserve),symbol['run_id'],symbol['symbol']))
        symbol['reserve_first']=fresh_reserve
    # The existing full inventory stress envelope remains reserved. Every first
    # actual opening additionally checks its flat first-lot stress before send.
    startup_projection(client,plan,instrument)
    if client.exchange=='BINANCE':
        client.prepare_grid_symbol(symbol['symbol'],str(symbol['leverage']),notional=str(Decimal(str(symbol['investment_usdt']))*Decimal(str(symbol['leverage']))))
    else:client.set_leverage(symbol['symbol'],str(symbol['leverage']))
    with worker.database.connect() as db:
        db.execute("UPDATE grid_run_symbols SET status='RUNNING',started_at=now(),center_price=%s,lower_price=%s,upper_price=%s,take_profit_price=%s,stop_loss_price=%s,tick_size=%s,error_text=NULL WHERE run_id=%s AND symbol=%s AND status='STARTING'",
            (rebased['centerPrice'],rebased['lowerPrice'],rebased['upperPrice'],rebased['takeProfitPrice'],rebased['stopLossPrice'],instrument['priceFilter']['tickSize'],symbol['run_id'],symbol['symbol']))
        db.execute('DELETE FROM grid_levels WHERE run_id=%s AND symbol=%s',(symbol['run_id'],symbol['symbol']))
        for index,price in enumerate(rebased['prices']):db.execute('INSERT INTO grid_levels(run_id,symbol,level_index,price) VALUES(%s,%s,%s,%s)',(symbol['run_id'],symbol['symbol'],index,price))
        fresh=db.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',(symbol['run_id'],symbol['symbol'])).fetchone()
    seed_long_openings(worker,client,fresh)
