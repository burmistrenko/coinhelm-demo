"""Account-scoped price changes for owned Calculator protection."""
from decimal import Decimal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .exchange.bybit import BybitError

COMMAND = 'UPDATE_CALCULATOR_PROTECTION'
OPEN = {'New', 'PartiallyFilled'}
ZERO = Decimal(0)


class CalculatorProtectionRequest(BaseModel):
    order_id: UUID = Field(alias='orderId')
    take_profit: Decimal | None = Field(None, alias='takeProfit', gt=0, max_digits=38, decimal_places=18)
    stop_loss: Decimal | None = Field(None, alias='stopLoss', ge=0, max_digits=38, decimal_places=18)


def queue_protection(database, user_id, account_id, payload):
    changes = [('take_profit_price', payload.take_profit), ('stop_loss_price', payload.stop_loss)]
    if all(value is None for _, value in changes):
        raise ValueError('Specify new TP or SL.')
    with database.connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(payload.order_id),))
        if db.execute("SELECT 1 FROM position_partial_closes WHERE owner_id=%s AND status IN ('PREPARING','SUBMITTING','UNCERTAIN','OPEN','CANCELLING') LIMIT 1",(payload.order_id,)).fetchone():
            raise ValueError('Complete or cancel the partial close first.')
        order = db.execute("""
            SELECT symbol, status FROM calculator_orders
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s FOR UPDATE
        """, (payload.order_id, user_id, account_id)).fetchone()
        if not order or order['status'] != 'ACTIVE':
            raise ValueError('No active Calculator position was found on the selected account.')
        pending = db.execute("""
            SELECT 1 FROM grid_commands WHERE calculator_order_id=%s AND command=%s
              AND status IN ('PENDING', 'PROCESSING') LIMIT 1
        """, (payload.order_id, COMMAND)).fetchone()
        if pending:
            raise ValueError('The previous change in TP/SL still requires reconciliation.')
        result = []
        for field, value in changes:
            if value is None:
                continue
            row = db.execute("""
                INSERT INTO grid_commands (user_id, exchange_connection_id, calculator_order_id,
                    symbol, command, take_profit_price, stop_loss_price)
                VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id
            """, (user_id, account_id, payload.order_id, order['symbol'], COMMAND,
                  value if field == 'take_profit_price' else None,
                  value if field == 'stop_loss_price' else None)).fetchone()
            result.append(row['id'])
    return result


def _target(command):
    return ('takeProfit', command['take_profit_price']) if command['take_profit_price'] is not None else (
        'stopLoss', command['stop_loss_price'])


def _position_matches(order, position):
    return bool(position and position.get('symbol') == order['symbol']
                and str(position.get('positionIdx')) == '0'
                and position.get('side') == ('Buy' if order['direction'] == 'LONG' else 'Sell')
                and Decimal(str(position.get('size') or '0')) > ZERO)


def _owned_tp(client, order, position):
    order_id, link = order.get('take_profit_exchange_order_id'), order.get('take_profit_order_link_id')
    if not order_id or not link:
        return None
    rows = client.open_orders_for_symbol(order['symbol']).get('list') or []
    matches = [row for row in rows
               if row.get('symbol') == order['symbol']
               and str(row.get('orderId')) == str(order_id) and row.get('orderLinkId') == link
               and row.get('orderStatus') in OPEN and row.get('orderType') == 'Limit'
               and row.get('reduceOnly') is True and row.get('timeInForce') in {'PostOnly', 'GTX'}
               and row.get('side') == ('Sell' if position['side'] == 'Buy' else 'Buy')]
    if len(matches) != 1:
        return None
    row = matches[0]
    remaining = row.get('leavesQty')
    if remaining in (None, ''):
        return None
    return row if Decimal(str(remaining)) == Decimal(str(position['size'])) else None


def _observed_price(client, order, position, field):
    if field == 'takeProfit':
        tp = _owned_tp(client, order, position)
        return Decimal(str(tp['price'])) if tp else None
    if position.get('stopLoss') is None:
        return None
    if getattr(client, 'exchange', None) == 'BINANCE' and position.get('stopLoss'):
        if position.get('stopLossScope') != 'FULL_POSITION':
            return None
    return Decimal(str(position['stopLoss'] or '0'))


def _record_confirmed(database, order, command, field, price):
    policy = {field: format(price, 'f')}
    with database.connect() as db:
        current = db.execute("""
            SELECT status FROM calculator_orders
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s FOR UPDATE
        """, (order['id'], order['user_id'], order['exchange_connection_id'])).fetchone()
        if not current or current['status'] != 'ACTIVE':
            return False
        claimed = db.execute("""
            UPDATE grid_commands SET status='DONE', error_text=NULL, processed_at=now()
            WHERE id=%s AND status='PROCESSING' RETURNING id
        """, (command['id'],)).fetchone()
        if not claimed:
            return False
        db.execute("""
            UPDATE calculator_orders SET quote_payload=quote_payload || jsonb_build_object(
                'positionProtection', COALESCE(quote_payload->'positionProtection','{}'::jsonb) || %s::jsonb),
                take_profit_price=CASE WHEN %s THEN %s ELSE take_profit_price END,
                active_stop_loss_price=CASE WHEN %s THEN NULLIF(%s,0) ELSE active_stop_loss_price END,
                updated_at=now()
            WHERE id=%s
        """, (Jsonb(policy), field == 'takeProfit', price, field == 'stopLoss', price, order['id']))
    return True


def apply_protection(worker, command):
    """The command claim precedes the single native write. Recovery reads only."""
    with worker.database.connect() as db:
        order = db.execute("""
            SELECT * FROM calculator_orders
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s AND symbol=%s
        """, (command['calculator_order_id'], command['user_id'],
              command['exchange_connection_id'], command['symbol'])).fetchone()
    if not order or order['status'] != 'ACTIVE':
        raise ValueError('The Calculator position is no longer active.')
    symbol = order['symbol']
    field, price = _target(command)
    with worker._client(str(order['user_id']), connection_id=str(order['exchange_connection_id'])) as client:
        entry = worker._history_match(client, order, 'order_link_id') or {}
        if (str(entry.get('orderId')) != str(order['exchange_order_id'])
                or entry.get('orderStatus') not in {'Filled', 'Cancelled', 'Rejected', 'Deactivated', 'PartiallyFilledCanceled'}):
            raise ValueError('Wait for the entry order to complete.')
        position = _one_position(client, order)
        if Decimal(str(position['size'])) > Decimal(str(entry.get('cumExecQty') or '0')):
            raise ValueError('The position volume exceeds the confirmed Calculator entry.')
        current = _observed_price(client, order, position, field)
        if current is None:
            raise ValueError('The exchange has not confirmed the current defense of this position.')
        if current == price:
            _record_confirmed(worker.database, order, command, field, price)
            return
        if price:
            instrument = next((row for row in client.instrument_info(symbol)['list']
                               if row.get('symbol') == symbol), None)
            tick = Decimal(str((instrument or {}).get('priceFilter', {}).get('tickSize') or '0'))
            if tick <= ZERO or price % tick:
                raise ValueError('The price must correspond to the exchange price step.')
        if field == 'takeProfit':
            book = client.orderbook(symbol, limit=1)
            levels = book.get('b' if position['side'] == 'Buy' else 'a') or []
            if not levels or Decimal(str(levels[0][0])) <= ZERO:
                raise ValueError('The exchange has not confirmed the order book price for TP.')
            opposite = Decimal(str(levels[0][0]))
            if (price <= opposite if position['side'] == 'Buy' else price >= opposite):
                raise ValueError('The TP price crosses the order book. Specify the price for PostOnly.')
        elif price:
            ticker = next((row for row in client.neutral_ticker(symbol)['list']
                           if row.get('symbol') == symbol), {})
            last = Decimal(str(ticker.get('lastPrice') or '0'))
            if last <= ZERO or (price >= last if position['side'] == 'Buy' else price <= last):
                raise ValueError('SL should be lower than the last price for LONG and higher for SHORT.')

        try:
            if field == 'takeProfit':
                client.amend_order(symbol, order_id=str(order['take_profit_exchange_order_id']), price=format(price, 'f'))
            else:
                client.set_trading_stop(symbol, stop_loss=format(price, 'f') if price else None)
        except BybitError as exc:
            if exc.rejected or getattr(exc, 'not_sent', False):
                raise
            # Missing acknowledgement may still mean the write succeeded.
        except Exception:
            # An unexpected transport outcome must not replay the write.
            pass
        try:
            after = _one_position(client, order)
            if _observed_price(client, order, after, field) == price:
                _record_confirmed(worker.database, order, command, field, price)
        except Exception:
            # Keep PROCESSING if observation or persistence failed after send.
            pass


def _one_position(client, order):
    active = [row for row in client.position(order['symbol']).get('list', [])
              if row.get('symbol') == order['symbol'] and Decimal(str(row.get('size') or '0')) > ZERO]
    if len(active) != 1 or not _position_matches(order, active[0]):
        raise ValueError('The exchange did not confirm the open One-way position of the Calculator.')
    return active[0]


def reconcile_protection(worker, client, order, position):
    """Confirm observed writes and suspend maintenance only for uncertain sides."""
    with worker.database.connect() as db:
        commands = db.execute("""
            SELECT * FROM grid_commands WHERE calculator_order_id=%s AND command=%s
              AND status='PROCESSING' ORDER BY id
        """, (order['id'], COMMAND)).fetchall()
    policy = dict((order.get('quote_payload') or {}).get('positionProtection') or {})
    blocked = set()
    for command in commands:
        field, price = _target(command)
        if not position or order['status'] != 'ACTIVE':
            worker._finish_command(command['id'], 'The position was changed or closed before TP/SL confirmation.')
        elif not _position_matches(order, position):
            blocked.add(field)
        else:
            try:
                observed = _observed_price(client, order, position, field)
                if observed == price:
                    if _record_confirmed(worker.database, order, command, field, price):
                        policy[field] = format(price, 'f')
                    else:
                        blocked.add(field)
                elif field == 'takeProfit' and observed is None:
                    native = worker._history_match(client, order, 'take_profit_order_link_id') or {}
                    if (str(native.get('orderId')) == str(order['take_profit_exchange_order_id'])
                            and native.get('orderStatus') in {'Cancelled', 'Rejected', 'Deactivated'}):
                        worker._finish_command(command['id'], 'The exchange removed TP during the change. The new level has not been confirmed.')
                    else:
                        blocked.add(field)
                else:
                    blocked.add(field)
            except (BybitError, ValueError, ArithmeticError, KeyError):
                blocked.add(field)
    return policy, blocked
