"""User-confirmed Grid restoration inside an existing cycle, on both adapters.

Caller holds the run and account operation locks. Every cancel/margin/order send
is preceded by a committed identity. Recovery reads those identities; it never
repeats an uncertain write. Original orders, ENTRY and cycle dates are retained.
"""
import json
import time
import uuid
from contextlib import nullcontext
from decimal import Decimal, ROUND_DOWN

from psycopg.types.json import Jsonb

from . import grid_extra_buy as extra
from .exchange.grid_margin import risk_facts, stable, confirmed_addition, current_collateral
from .grid_flexible_cash import available_usdt, margin_mode
from .grid_inventory import snapshot as inventory_snapshot
from .grid_ledger import _fees_usdt

BUSY = ('CANCELLING', 'MARGIN_SUBMITTING', 'MARGIN_ACCEPTED', 'RESTORING', 'UNCERTAIN')
NATIVE_FINAL = {'Filled', 'Cancelled', 'Rejected', 'Deactivated', 'PartiallyFilledCanceled'}


def clean(value):
    return json.loads(json.dumps(value, default=str))


def get(db, identity, symbol):
    with db.connect() as c:
        row = c.execute('SELECT * FROM grid_restorations WHERE id=%s AND run_id=%s AND symbol=%s AND cycle_generation=%s',
                        (identity, symbol['run_id'], symbol['symbol'], symbol['cycle_generation'])).fetchone()
    if not row:
        raise ValueError('No Grid restoration was found for the selected cycle.')
    return row


def view(row):
    return dict(restoreId=str(row['id']), status=row['status'], message=row['message'],
                config=row['config'], quote=row['proof'].get('quote'),
                cancellations=row['proof'].get('cancellations', []), events=row['events'])


def save(db, row, status, message, proof=None, *, connection=None, **fields):
    if not set(fields) <= {'margin_sent_ms', 'margin_response', 'margin_confirmed'}:
        raise ValueError('Invalid restoration fields')
    event = dict(status=status, message=message, atMs=int(time.time()*1000))
    with (nullcontext(connection) if connection is not None else db.connect()) as c:
        return c.execute('UPDATE grid_restorations SET status=%s,message=%s,proof=%s,'
                         'events=events || %s,updated_at=now()' + ''.join(','+k+'=%s' for k in fields) +
                         ' WHERE id=%s RETURNING *',
                         (status, message, Jsonb(clean(proof if proof is not None else row['proof'])),
                          Jsonb([event]), *[Jsonb(clean(v)) if k == 'margin_response' else v for k, v in fields.items()], row['id'])).fetchone()


def defaults(symbol):
    from .grid_geometry import buy_count
    buys = buy_count(symbol)
    return dict(quantity=str(symbol['quantity_per_cell']), stepPct=str(symbol['step_pct']),
                buyCells=buys, sellCells=int(symbol['grid_count'])-buys,
                minimumNet=str(symbol['min_net_profit_usdt']), maxCapitalUsdt='', centerPrice='')


def configuration(raw):
    fields = {'quantity', 'stepPct', 'buyCells', 'sellCells', 'minimumNet', 'maxCapitalUsdt', 'centerPrice'}
    if set(raw) != fields:
        raise ValueError('You need volume, step, BUY/SELL number, NET minimum and additional capital limit.')
    result = dict(raw)
    for name in ('buyCells', 'sellCells'):
        if type(raw[name]) is not int or not 1 <= raw[name] <= 40:
            raise ValueError('The number of BUY and SELL must be from 1 to 40.')
    for name in ('quantity', 'stepPct', 'minimumNet', 'maxCapitalUsdt'):
        result[name] = str(extra.num(raw[name]))
    if min(extra.num(result[k]) for k in ('quantity', 'stepPct', 'maxCapitalUsdt')) <= 0 or extra.num(result['stepPct']) >= 100:
        raise ValueError('Volume and capital must be positive; step - from 0 to 100%.')
    result['centerPrice'] = str(extra.num(raw['centerPrice'])) if raw['centerPrice'] not in ('', None) else ''
    return result


def position(client, symbol):
    rows = client.position(symbol['symbol']).get('list')
    if not isinstance(rows, list):
        raise ValueError('The exchange\'s position has not been confirmed.')
    exact = [p for p in rows if p.get('symbol') == symbol['symbol'] and extra.num(p.get('size')) > 0]
    if len(exact) != 1 or exact[0].get('side') != 'Buy' or str(exact[0].get('positionIdx')) != '0':
        raise ValueError('You need an open one-way LONG position; a new entry is not created.')
    p = exact[0]
    if (extra.num(p.get('leverage')) != extra.num(symbol['leverage'])
            or extra.num(p.get('takeProfit') or 0) != extra.num(symbol['take_profit_price'] or 0)
            or extra.num(p.get('stopLoss') or 0) != extra.num(symbol['stop_loss_price'] or 0)
            or extra.num(symbol['take_profit_price'] or 0) <= 0):
        raise ValueError('Leverage or existing TP/SL has changed; Check your position\'s defense first.')
    if margin_mode(client, symbol['symbol']) != 'ISOLATED_MARGIN':
        raise ValueError('Grid restoration requires Isolated margin.')
    return p


def inspect(db, client, symbol):
    from .grid_downside_protection import grid_open_orders
    from .grid_order_price import native_fact
    if symbol['status'] != 'POSITION_ONLY':
        raise ValueError('Grid restoration is available only for a retained position.')
    p = position(client, symbol)
    with db.connect() as c:
        orders = c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                           extra.scope(symbol)).fetchall()
        pairs = c.execute('SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_generation=%s',
                          (symbol['run_id'], symbol['symbol'], symbol['cycle_generation'])).fetchall()
    if any(o['status'] in {'SUBMISSION_UNCERTAIN', 'RESEED_PLANNED', 'EXTRA_BUY_READY'} for o in orders):
        raise ValueError('A submission has an unconfirmed outcome. Wait for reconciliation first.')
    if any(p['status'] not in {'QUOTED', 'DONE', 'STOPPED', 'BUY_PENDING', 'SELL_OPEN'} for p in pairs):
        raise ValueError('The rescue pair completes the operation; wait for verification.')
    if any((p.get('cancel_requested') or p.get('stop_requested')) and p['status'] not in {'QUOTED','DONE','STOPPED'} for p in pairs):
        raise ValueError('Lifebuoy pair cancellation is already in progress. Wait for confirmation.')
    owned = [dict(o) for o in orders if o.get('exchange_order_id')]
    for pair in pairs:
        if pair.get('sell_order_id'):
            owned.append(dict(exchange_order_id=pair['sell_order_id'], order_link_id=pair['sell_link_id'],
                              side='Sell', price=pair['sell_price'], quantity=pair['sell_quantity'], pair_id=pair['id']))
    by_id = {str(o['exchange_order_id']): o for o in owned}
    if len(by_id) != len(owned):
        raise ValueError('Ambiguous ownership of exchange orders.')
    cancellations = []
    for fact in grid_open_orders(client, symbol, owned):
        o = by_id[str(fact['orderId'])]
        if o.get('role') == 'FINAL_CLOSE':
            # Preserve the existing separately owned maker TP as well as the
            # exchange-native full-position fallback throughout restoration.
            if (o['side'] != 'Sell' or extra.num(fact.get('price')) != extra.num(symbol['take_profit_price'])
                    or fact.get('reduceOnly') is not True):
                raise ValueError('The final TP is not confirmed.')
            continue
        f = native_fact(client, symbol['symbol'], str(fact['orderId']), o['order_link_id'], o['side'], o['quantity'])
        if f['orderStatus'] not in {'New', 'PartiallyFilled'}:
            raise ValueError('The order is being amended; update the calculation.')
        pair = next((v for v in pairs if str(v.get('sell_order_id')) == str(f['orderId'])
                     or (o.get('extra_buy_batch_id') and str(v['batch_id']) == str(o['extra_buy_batch_id']))), None)
        cancellations.append(dict(nativeOrderId=str(f['orderId']), orderLinkId=o['order_link_id'], side=o['side'],
            quantity=str(o['quantity']), price=str(f['price']), executedQuantity=str(extra.num(f['cumExecQty'])),
            remainingQuantity=str(extra.num(o['quantity'])-extra.num(f['cumExecQty'])),
            orderId=str(o['id']) if o.get('id') else None, pairId=str(pair['id']) if pair else None, status='PLANNED'))
    return p, sorted(cancellations, key=lambda o: o['nativeOrderId'])


def source_fee_unit(source, fee_marks):
    fees = [_fees_usdt({f['asset']: extra.num(f['fee'])}, fee_marks) for f in source['fillFees']]
    if any(f is None for f in fees) or not fees:
        raise ValueError('There is no estimate of the actual fees of the original BUY.')
    return max(fee / extra.num(fill['quantity']) for fee, fill in zip(fees, source['fillFees']))


def allocate(sources, config, prices, instrument, average, maker, taker, fee_marks):
    """Each native SELL owns one exact acquired source. Split a cell explicitly.

    Never forge a combined BUY, reuse a previously sold source, or hide native
    minimum-size dust. Too-small split allocations block the proposed geometry.
    """
    from .multi_grid import _close_floor
    quantity = extra.num(config['quantity'])
    lot = instrument['lotSizeFilter']; tick = extra.num(instrument['priceFilter']['tickSize'])
    pool = [dict(s, quantity=extra.num(s['quantity'])) for s in sources]
    result = []
    for cell, price in enumerate(prices):
        remaining = quantity
        for source in pool:
            amount = min(remaining, source['quantity'])
            if not amount:
                continue
            if (amount % extra.num(lot['qtyStep']) or amount < extra.num(lot['minOrderQty'])
                    or amount > extra.num(lot['maxOrderQty']) or amount * price < extra.num(lot['minNotionalValue'])):
                raise ValueError('Splitting SELL orders by their source BUY fills produces quantities below the exchange minimums. Change the quantity or the number of SELL orders.')
            minimum = extra.num(config['minimumNet']) * amount / quantity
            fee_unit = source_fee_unit(source, fee_marks)
            floor = extra.ceil(max(_close_floor(average, amount, minimum, taker, maker),
                                  (amount * average + amount * fee_unit + minimum) / (amount * (1-maker))), tick)
            if price < floor:
                raise ValueError(f'SELL {price} does not cover the actual fees of the source; You need a level not lower than {floor}.')
            result.append(dict(side='Sell', quantity=str(amount), price=str(price), sourceOrderId=source['orderId'],
                               sourceNativeOrderId=source['nativeOrderId'], cell=cell, minimumNet=str(minimum)))
            source['quantity'] -= amount
            remaining -= amount
            if not remaining:
                break
        if remaining:
            raise ValueError('The remainder of the original acquisitions does not cover the SELL cells.')
    return result


def calculate(db, client, symbol, config, *, frozen_center=None):
    """Read-only: full owned inventory plus the shared native all-BUY model."""
    from .multi_grid import _close_floor
    p, cancellations = inspect(db, client, symbol)
    sources, _ = inventory_snapshot(db, client, symbol, p)
    instruments = client.instrument_info(symbol['symbol']).get('list') or []
    instrument = next(i for i in instruments if i['symbol'] == symbol['symbol'])
    rates = [f for f in client.fee_rate(symbol['symbol']).get('list', []) if f['symbol'] == symbol['symbol']]
    if len(rates) != 1:
        raise ValueError('Account fees are not confirmed.')
    maker, taker = (max(extra.num(symbol[k]), extra.num(rates[0][f])) for k, f in
                    [('maker_fee_rate', 'makerFeeRate'), ('taker_fee_rate', 'takerFeeRate')])
    if not 0 <= maker < 1 or not 0 <= taker < 1:
        raise ValueError('Incorrect fees.')
    tick = extra.num(instrument['priceFilter']['tickSize']); quantity = extra.num(config['quantity'])
    book = client.orderbook(symbol['symbol'], limit=1)
    anchor = min(extra.num(p['markPrice']), extra.num(book['b'][0][0]), extra.num(p['avgPrice']))
    center = extra.num(frozen_center or config.get('centerPrice') or ((anchor/tick).to_integral_value(rounding=ROUND_DOWN)*tick))
    if center <= 0 or center > anchor or center % tick:
        raise ValueError('The center must align with the tick size and be no higher than Mark, bid or the average entry price.')
    step = extra.ceil(center * extra.num(config['stepPct']) / 100, tick)
    prices = [center-step*(i+1) for i in range(config['buyCells'])]
    reserve = extra.num(p['size']) - quantity * config['sellCells']
    if reserve < quantity:
        raise ValueError('After distributing the SELL, there must be at least one cell left for the common TP.')
    first_sell = extra.ceil(max(center+step, extra.num(p['avgPrice'])+step,
                               _close_floor(extra.num(p['avgPrice']), quantity, extra.num(config['minimumNet']), taker, maker)), tick)
    sell_prices = [first_sell+step*i for i in range(config['sellCells'])]
    if sell_prices[-1] >= extra.num(symbol['take_profit_price']):
        raise ValueError('The SELL ladder does not fit below the current TP.')
    marks = {}
    assets = {asset for s in sources for asset, amount in s['feeByAsset'].items() if extra.num(amount)} - {'USDT'}
    if assets:
        if client.exchange != 'BINANCE' or assets != {'BNB'}:
            raise ValueError('No valuation is available for the fee assets of the original purchases.')
        marks['BNB'] = client.mark_price('BNBUSDT')['price']
    for s in sources:
        s['originalQuantity'] = s['quantity']
    maximum_fee_unit = max(source_fee_unit(s, marks) for s in sources)
    first_sell = extra.ceil(max(first_sell, (quantity * extra.num(p['avgPrice']) + quantity * maximum_fee_unit
                             + extra.num(config['minimumNet'])) / (quantity * (1-maker))), tick)
    sell_prices = [first_sell+step*i for i in range(config['sellCells'])]
    if sell_prices[-1] >= extra.num(symbol['take_profit_price']):
        raise ValueError('A SELL price covering actual fees does not fit below the existing TP.')
    filters = instrument['priceFilter']
    for price in [*prices, *sell_prices]:
        if (price <= 0 or (filters.get('minPrice') and price < extra.num(filters['minPrice']))
                or (filters.get('maxPrice') and extra.num(filters['maxPrice']) > 0 and price > extra.num(filters['maxPrice']))):
            raise ValueError('The price of the new grid goes beyond the exchange’s native filters.')
    sells = allocate(sources, config, sell_prices, instrument, extra.num(p['avgPrice']), maker, taker, marks)
    risk = risk_facts(client, symbol['symbol'], p, instrument, taker)
    scoped = dict(symbol, status='RUNNING', buy_paused=False, quantity_per_cell=quantity,
                  min_net_profit_usdt=extra.num(config['minimumNet']), maker_fee_rate=maker, taker_fee_rate=taker,
                  extra_buy_step=step, geometry_parameters=dict(buyCells=config['buyCells']))
    scoped['_lifebuoy_peer_sells'] = [{'price': str(v)} for v in sell_prices]
    if symbol.get('downside_protection_enabled'):
        # The saved policy is retained, but the new ladder must not already be
        # beyond its protective stop admission at the moment it is enabled.
        from .grid_downside_protection import trigger_price
        scoped['extra_buy_downside_threshold'] = trigger_price(symbol, [{'price': str(v)} for v in sorted(prices+[center]+sell_prices)])
    quote = extra.calculate(scoped, dict(p, marginMode='ISOLATED_MARGIN', _extra_margin_risk=risk),
                            instrument, book, available_usdt(client), config['buyCells'], prices=prices, target=Decimal('.03'))
    # Cancelled peers are not hypothetical free funds. Final admission is only
    # possible after every old pending order has native terminal proof.
    quote.update(center=str(center), stepPct=config['stepPct'], sells=sells, sellPrices=list(map(str, sell_prices)),
                 tpReserveQuantity=str(reserve), maker=str(maker), taker=str(taker),
                 sources=clean(sources), feeMarks=marks, cancellations=cancellations,
                 requiresCancellation=bool(cancellations), takeProfit=str(symbol['take_profit_price']),
                 stopLoss=str(symbol.get('stop_loss_price') or 0), leverage=str(symbol['leverage']))
    quote['affordable'] = quote['affordable'] and extra.num(quote['totalUsdt']) <= extra.num(config['maxCapitalUsdt'])
    final = position(client, symbol)
    if not stable(final, risk) or inspect(db, client, symbol)[1] != cancellations:
        raise ValueError('The position or orders changed during calculation.')
    return clean(quote)


def quote(db, client, symbol, raw):
    config = configuration(raw)
    proof = calculate(db, client, symbol, config)
    with db.connect() as c:
        before_levels = c.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s ORDER BY level_index',
                                  extra.scope(symbol)[:2]).fetchall()
        row = c.execute('''INSERT INTO grid_restorations(id,run_id,symbol,cycle_number,cycle_generation,status,config,proof,events)
            VALUES (%s,%s,%s,%s,%s,'QUOTED',%s,%s,%s) RETURNING *''',
            (uuid.uuid4(), *extra.scope(symbol), symbol['cycle_generation'], Jsonb(config),
             Jsonb(dict(quote=proof, cancellations=proof['cancellations'], beforePlan=clean(symbol), beforeLevels=clean(before_levels))),
             Jsonb([dict(status='QUOTED', atMs=int(time.time()*1000), message='Calculation of restoration of the original cycle.')]))).fetchone()
    return view(row)


def cancel(db, client, symbol, row):
    if row['status'] != 'QUOTED':
        return view(row)
    _, fresh = inspect(db, client, symbol)
    if fresh != row['proof']['cancellations']:
        raise ValueError('The composition or execution of orders has changed. A new estimate is required before cancellation.')
    with db.connect() as c:
        c.execute("UPDATE grid_lifebuoys SET stop_requested=true,cancel_requested=true,updated_at=now() WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status NOT IN ('DONE','STOPPED')",
                  (symbol['run_id'], symbol['symbol'], symbol['cycle_generation']))
        c.execute("UPDATE grid_lifebuoys SET status='STOPPED',message='The old calculation was canceled before the Grid was restored.' WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='QUOTED'",
                  (symbol['run_id'], symbol['symbol'], symbol['cycle_generation']))
        row = save(db, row, 'CANCELLING', 'The owner authorized cancellation. Reconciling the exact exchange orders.', connection=c)
    return view(row)


def reconcile_cancellations(worker, client, run, symbol, row):
    from .grid_order_price import native_fact
    db = worker.database; proof = row['proof']; orders = proof['cancellations']
    for item in orders:
        if item['status'] == 'DONE':
            continue
        f = native_fact(client, symbol['symbol'], item['nativeOrderId'], item['orderLinkId'], item['side'], item['quantity'])
        filled = extra.num(f['cumExecQty'])
        if f['orderStatus'] in NATIVE_FINAL:
            item.update(status='DONE', nativeStatus=f['orderStatus'], executedQuantity=str(filled),
                        remainingQuantity=str(extra.num(item['quantity'])-filled), nativeFact=clean(f))
            if item['orderId']:
                with db.connect() as c:
                    c.execute('UPDATE grid_orders SET status=%s,executed_quantity=%s,manual_cancelled=true,updated_at=now() WHERE id=%s',
                              ('FILLED' if f['orderStatus'] == 'Filled' else 'CANCELLED', filled, item['orderId']))
            row = save(db, row, 'CANCELLING', 'The terminal status of the order is confirmed by the exchange.', proof)
            continue
        if item['status'] == 'PLANNED':
            item['status'] = 'SUBMITTING'
            row = save(db, row, 'CANCELLING', 'Cancellation of the exact order is recorded before submission.', proof)
            try:
                client.cancel_order(symbol['symbol'], order_id=item['nativeOrderId'])
            except Exception as exc:
                # Even a rejected cancel is not blindly repeated. An owner can
                # inspect and explicitly retry through a new operation later.
                row = save(db, row, 'CANCELLING', 'The cancellation response requires verification, repetition is prohibited: '+str(exc), proof)
            return row
        return save(db, row, 'CANCELLING', 'Awaiting final confirmation of cancellation; the request is not resubmitted.', proof)
    if proof.get('abortRestoring'):
        return finish(worker, row, symbol, 'Restoration is interrupted: new intentions are canceled, submitted orders are reconciled and canceled.')
    # All current legs are terminal. Existing pair finalization now performs
    # only exact terminal reads and fee attribution, including a full-fill race.
    from .grid_lifebuoy import supervise as supervise_pairs
    p = next((p for p in client.position(symbol['symbol']).get('list', []) if p['symbol'] == symbol['symbol']), {})
    if supervise_pairs(worker, client, run, dict(symbol, status='POSITION_ONLY'), p):
        return save(db, row, 'CANCELLING', 'Orders canceled. Reconciling Lifebuoy pair fills and fees.', proof)
    if extra.num(p.get('size', 0)) == 0 or symbol['status'] != 'POSITION_ONLY':
        return save(db, row, 'ABORTED', 'orders have been verified. The position has been closed or its management has changed; recovery does not trigger a new entry.', proof)
    # Reject any new/external orders rather than broad-cancelling a symbol.
    if inspect(db, client, symbol)[1]:
        return save(db, row, 'REQUOTE', 'New orders found. A new calculation is needed; the grid is not running.', proof)
    return save(db, row, 'REQUOTE', 'Cancellation confirmed. Fills are preserved; calculate the grid using the actual remaining quantity.', proof)


def pre_send(worker, client, symbol, row, orders, order):
    """Renew whole-ladder risk, cash, identity, fees and source NET before send."""
    from .grid_downside_protection import grid_open_orders
    quote = row['proof']['quote']; config = row['config']
    p = position(client, symbol)
    if extra.num(p['size']) != extra.num(quote['size']) or extra.num(p['avgPrice']) != extra.num(quote['average']):
        raise ValueError('The volume or average has changed; the unsent balance requires a new calculation.')
    with worker.database.connect() as c:
        finals = c.execute("SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='FINAL_CLOSE'",
                           extra.scope(symbol)).fetchall()
    native = grid_open_orders(client, symbol, [*orders, *finals])
    by_id = {str(o['exchange_order_id']): o for o in orders if o.get('exchange_order_id')}
    accepted_im = Decimal(0)
    for n in native:
        o = by_id.get(str(n['orderId']))
        if not o:
            if str(n['orderId']) not in {str(f['exchange_order_id']) for f in finals}:
                raise ValueError('An unconfirmed request has appeared.')
            continue
        from .grid_order_price import native_fact
        f = native_fact(client, symbol['symbol'], str(n['orderId']), o['order_link_id'], o['side'], o['quantity'])
        if extra.num(f['price']) != extra.num(o['price']) or extra.num(f['cumExecQty']) != 0:
            raise ValueError('The accepted order has changed or started to be executed.')
        if o['side'] == 'Buy':
            accepted_im += extra.num(o['quantity']) * extra.num(o['price']) / extra.num(symbol['leverage'])
    instrument = next(i for i in client.instrument_info(symbol['symbol'])['list'] if i['symbol'] == symbol['symbol'])
    fees = [f for f in client.fee_rate(symbol['symbol'])['list'] if f['symbol'] == symbol['symbol']]
    if len(fees) != 1:
        raise ValueError('New fees have not been confirmed.')
    maker = max(extra.num(quote['maker']), extra.num(fees[0]['makerFeeRate']))
    taker = max(extra.num(quote['taker']), extra.num(fees[0]['takerFeeRate']))
    risk = risk_facts(client, symbol['symbol'], p, instrument, taker)
    scoped = dict(symbol, status='RUNNING', buy_paused=False, extra_buy_step=extra.num(quote['step']),
                  maker_fee_rate=maker, taker_fee_rate=taker)
    fresh = extra.calculate(scoped, dict(p, marginMode='ISOLATED_MARGIN', _extra_margin_risk=risk), instrument,
                            client.orderbook(symbol['symbol'], limit=1), available_usdt(client)+accepted_im,
                            config['buyCells'], prices=quote['prices'], target=Decimal('.03'))
    if (extra.num(fresh['marginUsdt']) > 0 or not fresh['affordable']
            or extra.num(fresh['feeReserveUsdt']) > extra.num(quote['feeReserveUsdt'])):
        raise ValueError('Fresh risks, fees or free funds do not cover the confirmed grid.')
    if order['side'] == 'Sell':
        pricing = dict(scoped, quantity_per_cell=order['quantity'], min_net_profit_usdt=order['cell_min_net_usdt'])
        floor, allowed = worker._live_safe_sell_target(client, pricing, order['price'],
            paired_order_id=order['paired_order_id'], level_index=order['level_index'])
        if not allowed or extra.num(floor) > extra.num(order['price']):
            raise ValueError('SELL no longer covers actual fees and minimum NET.')
    final = position(client, symbol)
    if not stable(final, risk):
        raise ValueError('The position changed before submission.')
    return p


def apply(worker, client, run, symbol, row):
    db = worker.database
    if row['status'] != 'QUOTED':
        return view(row)
    old = row['proof']['quote']
    if old['requiresCancellation']:
        raise ValueError('First, confirm the cancellation of the pairs, wait for reconciliation and calculate again.')
    worker._assert_new_live_exposure_enabled(run['id'])
    fresh = calculate(db, client, symbol, row['config'], frozen_center=old['center'])
    keys = ('size', 'average', 'prices', 'sells', 'tpReserveQuantity', 'takeProfit', 'stopLoss', 'sources')
    if (fresh['requiresCancellation'] or not fresh['affordable'] or any(fresh[k] != old[k] for k in keys)
            or extra.num(fresh['marginUsdt']) > extra.num(old['marginUsdt'])
            or extra.num(fresh['totalUsdt']) > extra.num(old['totalUsdt'])):
        return view(save(db, row, 'QUOTED', 'Conditions have changed. Check the updated calculation and confirm again.',
                         dict(row['proof'], quote=fresh, cancellations=fresh['cancellations'])))
    row = save(db, row, 'MARGIN_SUBMITTING' if extra.num(fresh['marginUsdt']) else 'MARGIN_ACCEPTED',
               'The restoration is confirmed by the owner.', dict(row['proof'], quote=fresh),
               margin_sent_ms=int(time.time()*1000), margin_confirmed=not bool(extra.num(fresh['marginUsdt'])))
    if extra.num(fresh['marginUsdt']):
        try:
            response = client.add_margin(symbol['symbol'], fresh['marginUsdt'])
        except Exception as exc:
            return view(save(db, row, 'ABORTED' if getattr(exc, 'rejected', False) else 'UNCERTAIN',
                             'BUY/SELL has not been sent. top-up result: '+str(exc)))
        row = save(db, row, 'MARGIN_ACCEPTED', 'We are waiting for confirmation of the exchange margin.', margin_response=response)
    return view(row)


def prepare_orders(worker, client, run, symbol, row):
    """Re-admit, then atomically install a new working revision and intentions."""
    db = worker.database; old = row['proof']['quote']
    worker._assert_new_live_exposure_enabled(run['id'])
    fresh = calculate(db, client, symbol, row['config'], frozen_center=old['center'])
    if (fresh['requiresCancellation'] or fresh['size'] != old['size'] or fresh['average'] != old['average']
            or fresh['sells'] != old['sells'] or fresh['sources'] != old['sources']
            or extra.num(fresh['marginUsdt']) > 0 or not fresh['affordable']):
        return save(db, row, 'ABORTED', 'After the top-up, the conditions changed. The margin remains in the position; a new calculation is needed.')
    config = row['config']; buys = config['buyCells']; q = extra.num(config['quantity'])
    center = extra.num(old['center']); step = extra.num(old['step'])
    levels = [center + step*(i-buys) for i in range(buys+config['sellCells']+1)]
    previous_extra = symbol.get('extra_buy_capital') or {}
    generation = str(symbol['cycle_generation'])
    extra_before = extra.num(previous_extra.get('quantity', 0)) if previous_extra.get('generation') == generation else Decimal(0)
    previous_state = symbol.get('restoration_state') or {}
    state = dict(restoreId=str(row['id']), generation=generation, inventoryCap=str(extra.num(old['size'])+q*buys),
                 extraQuantityAtRestore=str(extra_before), cycleEntryPrice=previous_state.get('cycleEntryPrice', str(symbol['center_price'])))
    with db.connect() as c:
        current = c.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s FOR UPDATE', extra.scope(symbol)[:2]).fetchone()
        pending = c.execute("SELECT 1 FROM grid_commands WHERE run_id=%s AND status IN ('PENDING','PROCESSING') LIMIT 1", (run['id'],)).fetchone()
        if current['status'] != 'POSITION_ONLY' or str(current['cycle_generation']) != generation or pending:
            raise ValueError('The position or control command changed; the new grid was not placed.')
        c.execute('UPDATE grid_orders SET trading_retired=true WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role IN (\'CELL_BUY\',\'CELL_SELL\')', extra.scope(symbol))
        c.execute("UPDATE grid_lifebuoys SET status='STOPPED',stop_requested=true,message='The old calculation was canceled when the Grid was restored.' WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='QUOTED'",
                  (symbol['run_id'], symbol['symbol'], symbol['cycle_generation']))
        c.execute("UPDATE grid_extra_buy_batches SET status='ABORTED',message='Calculation was canceled when Grid was restored.',updated_at=now() WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='QUOTED'",
                  (symbol['run_id'], symbol['symbol'], symbol['cycle_generation']))
        c.execute("UPDATE grid_lifebuoys SET observation=observation || %s WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='STOPPED'",
                  (Jsonb(dict(restoredIntoGridId=str(row['id']))), symbol['run_id'], symbol['symbol'], symbol['cycle_generation']))
        c.execute('DELETE FROM grid_levels WHERE run_id=%s AND symbol=%s', extra.scope(symbol)[:2])
        for index, price in enumerate(levels):
            c.execute('INSERT INTO grid_levels(run_id,symbol,level_index,price) VALUES(%s,%s,%s,%s)', (*extra.scope(symbol)[:2], index, price))
        # No change to ENTRY, cycle identity, dates, PnL, leverage or protection.
        c.execute('''UPDATE grid_run_symbols SET center_price=%s,lower_price=%s,upper_price=%s,step_pct=%s,
            grid_count=%s,geometry_parameters=%s,quantity_per_cell=%s,min_net_profit_usdt=%s,
            initial_tp_reserve_quantity=%s,restoration_state=%s,maker_fee_rate=%s,taker_fee_rate=%s,
            buy_paused=false,buy_pause_state='ACTIVE',buy_trailing_state=NULL,buy_reentry_state=NULL,
            sell_reseed_state=NULL,error_text=NULL,updated_at=now() WHERE run_id=%s AND symbol=%s''',
            (center, levels[0], levels[-1], config['stepPct'], buys+config['sellCells'],
             Jsonb(dict(stepPct=config['stepPct'], buyCells=buys, sellCells=config['sellCells'],
                        takeProfitPct=str((extra.num(symbol['take_profit_price'])/center-1)*100))),
             q, config['minimumNet'], old['tpReserveQuantity'], Jsonb(state), old['maker'], old['taker'], *extra.scope(symbol)[:2]))
        # The newly reserved cash is explicit additional working capital. Already
        # deposited collateral is recorded separately by this restoration journal.
        free_before = extra.num(previous_extra.get('freeUsdt', 0)) if previous_extra.get('generation') == generation else Decimal(0)
        c.execute('UPDATE grid_run_symbols SET extra_buy_capital=%s WHERE run_id=%s AND symbol=%s',
                  (Jsonb(dict(generation=generation, quantity=str(extra_before),
                              freeUsdt=str(free_before+extra.num(old['buyReserveUsdt'])+extra.num(old['feeReserveUsdt'])))), *extra.scope(symbol)[:2]))
        intentions = [dict(side='Buy', quantity=str(q), price=price, level=buys-i-1) for i, price in enumerate(old['prices'])]
        intentions += [dict(s, level=buys+s['cell']+1) for s in old['sells']]
        for item in intentions:
            c.execute('''INSERT INTO grid_orders(id,run_id,symbol,cycle_number,level_index,order_link_id,role,side,
                order_type,price,quantity,status,reduce_only,post_only,paired_order_id,cell_min_net_usdt,restoration_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'Limit',%s,%s,'RESTORE_READY',%s,true,%s,%s,%s)''',
                (uuid.uuid4(), *extra.scope(symbol), item['level'], 'rst'+uuid.uuid4().hex,
                 'CELL_BUY' if item['side'] == 'Buy' else 'CELL_SELL', item['side'], item['price'], item['quantity'],
                 item['side'] == 'Sell', item.get('sourceOrderId'), item.get('minimumNet'), row['id']))
        c.execute("UPDATE grid_restorations SET status='RESTORING',updated_at=now() WHERE id=%s", (row['id'],))
    return get(db, row['id'], symbol)


def reconcile_orders(worker, client, run, symbol, row):
    """A committed unsent intention can send once. Unknown sends only read."""
    from .grid_order_price import native_fact
    db = worker.database; quote = row['proof']['quote']
    with db.connect() as c:
        orders = c.execute('SELECT * FROM grid_orders WHERE restoration_id=%s ORDER BY side DESC,level_index,id', (row['id'],)).fetchall()
    for o in orders:
        if o['status'] == 'RESTORE_READY':
            worker._assert_new_live_exposure_enabled(run['id'])
            try:
                p = pre_send(worker, client, symbol, row, orders, o)
            except (ValueError, ArithmeticError) as exc:
                return finish(worker, row, symbol, 'The unsubmitted remainder was discarded; accepted orders are now monitored normally: '+str(exc))
            book = client.orderbook(symbol['symbol'], limit=1)
            price = extra.num(o['price'])
            if ((o['side'] == 'Buy' and price >= min(extra.num(p['markPrice']), extra.num(book['b'][0][0])))
                    or (o['side'] == 'Sell' and price <= extra.num(book['b'][0][0]))):
                return finish(worker, row, symbol, 'The market has changed. Unsubmitted orders are withdrawn; accepted ones are saved.')
            with db.connect() as c:
                c.execute("UPDATE grid_orders SET status='SUBMISSION_UNCERTAIN' WHERE id=%s AND status='RESTORE_READY'", (o['id'],))
            try:
                result = client.place_order(symbol=symbol['symbol'], side=o['side'], order_type='Limit', quantity=str(o['quantity']),
                    price=str(o['price']), order_link_id=o['order_link_id'], time_in_force='PostOnly', reduce_only=o['reduce_only'])
            except Exception as exc:
                if getattr(exc, 'rejected', False):
                    with db.connect() as c:
                        c.execute("UPDATE grid_orders SET status='REJECTED',manual_cancelled=true WHERE id=%s", (o['id'],))
                    return finish(worker, row, symbol, 'The exchange rejected the order. Accepted orders are retained; the unsubmitted remainder was discarded: '+str(exc))
                return save(db, row, 'RESTORING', 'Submitting an order requires verification; repetition is prohibited: '+str(exc))
            if result.get('orderId'):
                with db.connect() as c:
                    c.execute('UPDATE grid_orders SET exchange_order_id=%s WHERE id=%s', (str(result['orderId']), o['id']))
            return save(db, row, 'RESTORING', 'The order has been sent. We are waiting for exact confirmation from the exchange.')
        if o['status'] == 'SUBMISSION_UNCERTAIN':
            from .grid_lifebuoy import exact_order
            if not o.get('exchange_order_id'):
                f, filled = exact_order(client, o)
            else:
                f = native_fact(client, symbol['symbol'], o['exchange_order_id'], o['order_link_id'], o['side'], o['quantity'])
                filled = extra.num(f['cumExecQty'])
            if extra.num(f['price']) != extra.num(o['price']):
                raise ValueError('The exchange did not confirm the price of the restored order.')
            with db.connect() as c:
                c.execute('UPDATE grid_orders SET exchange_order_id=%s,status=%s,executed_quantity=%s WHERE id=%s',
                          (str(f['orderId']), 'CANCELLED' if f['orderStatus'] in NATIVE_FINAL and f['orderStatus'] != 'Filled'
                           else 'SUBMITTED', filled, o['id']))
            if f['orderStatus'] in NATIVE_FINAL and f['orderStatus'] != 'Filled':
                with db.connect() as c:
                    c.execute('UPDATE grid_orders SET manual_cancelled=true WHERE id=%s', (o['id'],))
                return finish(worker, row, symbol, 'The exchange confirmed that the order reached a final state. Accepted orders are retained; unsubmitted orders are discarded.')
            return row
    return finish(worker, row, symbol, 'The Grid is restored to its original cycle. All orders are confirmed by the exchange; history saved.')


def finish(worker, row, symbol, message):
    db = worker.database
    with db.connect() as c:
        c.execute("UPDATE grid_orders SET status='CANCELLED',manual_cancelled=true,trading_retired=true WHERE restoration_id=%s AND status='RESTORE_READY'", (row['id'],))
        live = c.execute("SELECT 1 FROM grid_orders WHERE restoration_id=%s AND exchange_order_id IS NOT NULL AND status IN ('SUBMITTED','NEW','PARTIALLY_FILLED','SUBMISSION_UNCERTAIN') LIMIT 1", (row['id'],)).fetchone()
        c.execute("UPDATE grid_run_symbols SET status=%s,close_method=%s,error_text=NULL,updated_at=now() WHERE run_id=%s AND symbol=%s",
                  ('RUNNING' if live else 'POSITION_ONLY', None if live else 'RESTORE_ABORTED', *extra.scope(symbol)[:2]))
    return save(db, row, 'DONE' if live else 'ABORTED', message)


def abort_restoring(worker, client, symbol, row):
    """Retire unsent work and journal exact cancellation of already sent orders."""
    from .grid_lifebuoy import exact_order
    with worker.database.connect() as c:
        c.execute("UPDATE grid_orders SET status='CANCELLED',manual_cancelled=true,trading_retired=true WHERE restoration_id=%s AND status='RESTORE_READY'", (row['id'],))
        orders = c.execute("SELECT * FROM grid_orders WHERE restoration_id=%s AND status IN ('SUBMISSION_UNCERTAIN','SUBMITTED','NEW','PARTIALLY_FILLED')", (row['id'],)).fetchall()
    cancellations = []
    for o in orders:
        f, _ = exact_order(client, o)
        cancellations.append(dict(nativeOrderId=str(f['orderId']), orderLinkId=o['order_link_id'], side=o['side'],
            quantity=str(o['quantity']), price=str(o['price']), executedQuantity=str(f['cumExecQty']),
            remainingQuantity=str(extra.num(o['quantity'])-extra.num(f['cumExecQty'])),
            orderId=str(o['id']), pairId=None, status='PLANNED'))
    return save(worker.database, row, 'CANCELLING', 'The position closed or trading stopped. Canceling only the submitted restoration orders.',
                dict(row['proof'], cancellations=cancellations, abortRestoring=True))


def supervise(worker, client, run, symbol):
    db = worker.database
    with db.connect() as c:
        row = c.execute('SELECT * FROM grid_restorations WHERE run_id=%s AND symbol=%s AND status=ANY(%s) ORDER BY created_at LIMIT 1',
                        (symbol['run_id'], symbol['symbol'], list(BUSY))).fetchone()
    if not row:
        return False
    try:
        if str(row['cycle_generation']) != str(symbol['cycle_generation']):
            raise ValueError('The state of the cycle has changed; new orders are prohibited.')
        if row['status'] == 'CANCELLING':
            reconcile_cancellations(worker, client, run, symbol, row)
        elif row['status'] == 'MARGIN_ACCEPTED':
            if row['margin_confirmed'] or confirmed_addition(client, symbol['symbol'], dict(row, quote=row['proof']['quote'])):
                row = save(db, row, 'MARGIN_ACCEPTED', 'The margin is confirmed by the exchange.', margin_confirmed=True)
                positions = client.position(symbol['symbol']).get('list')
                if not isinstance(positions, list):
                    raise ValueError('Position not confirmed.')
                quantity = sum((extra.num(p['size']) for p in positions if p.get('symbol') == symbol['symbol']), Decimal(0))
                if (not quantity or symbol['status'] != 'POSITION_ONLY' or run.get('status') != 'RUNNING'
                        or (run.get('trading_mode') == 'LIVE' and not run.get('live_trading_enabled'))):
                    save(db, row, 'ABORTED', 'Margin reconciled. The position or trading permission changed; no new orders were submitted.')
                else:
                    prepare_orders(worker, client, run, symbol, row)
        elif row['status'] == 'RESTORING':
            positions = client.position(symbol['symbol']).get('list')
            if not isinstance(positions, list):
                raise ValueError('The position is not confirmed; Re-sending is prohibited.')
            quantity = sum((extra.num(p['size']) for p in positions if p.get('symbol') == symbol['symbol']), Decimal(0))
            if (not quantity or symbol['status'] != 'POSITION_ONLY' or run.get('status') != 'RUNNING'
                    or (run.get('trading_mode') == 'LIVE' and not run.get('live_trading_enabled'))):
                abort_restoring(worker, client, symbol, row)
            else:
                reconcile_orders(worker, client, run, symbol, row)
        # MARGIN_SUBMITTING/UNCERTAIN cannot infer a transfer response or retry.
    except Exception as exc:
        # Keep the durable send phase, and therefore its account lock, intact.
        with db.connect() as c:
            c.execute('UPDATE grid_restorations SET message=%s,updated_at=now() WHERE id=%s',
                      ('Restoration awaits reconciliation: '+str(exc), row['id']))
    return True
