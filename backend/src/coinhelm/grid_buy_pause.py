"""Persistent manual BUY admission; cancellation acknowledgements are not proof."""
from decimal import Decimal
import uuid


ZERO = Decimal('0')


def assert_policy_command(row, command):
    """A stale or unproven command cannot change the real BUY policy."""
    generation, revision = command.get('policy_cycle_generation'), command.get('policy_revision')
    if generation is None or revision is None:
        raise ValueError('The BUY command does not confirm the cycle generation; repeat the request.')
    if str(generation) != str(row['cycle_generation']) or revision != row['buy_policy_revision']:
        raise ValueError('Stale BUY command: the cycle or manual policy changed.')
    if command.get('policy_origin', 'MANUAL') != 'MANUAL':
        raise ValueError('Automatic BUY commands are forbidden: only manual ones are allowed.')


def exact_buy_fact(order, rows):
    matches = [row for row in rows if row.get('symbol') == order['symbol']
               and row.get('side') == 'Buy'
               and row.get('orderLinkId') == order['order_link_id']
               and (not order.get('exchange_order_id') or
                    str(row.get('orderId')) == str(order['exchange_order_id']))]
    if len(matches) != 1 or not matches[0].get('orderId'):
        raise ValueError('There is no unambiguous confirmation of BUY by its ID.')
    fact = matches[0]
    quantity = Decimal(str(fact['cumExecQty']))
    if not quantity.is_finite() or not ZERO <= quantity <= order['quantity']:
        raise ValueError('Incorrect executed BUY volume.')
    if Decimal(str(fact['qty'])) != order['quantity']:
        raise ValueError('BUY volume does not match the log.')
    return fact, quantity


class GridBuyPause:
    def _buy_is_paused(self, symbol):
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT buy_paused,cycle_generation FROM grid_run_symbols WHERE run_id = %s AND symbol = %s',
                (symbol['run_id'], symbol['symbol']),
            ).fetchone()
        # Missing ownership is never authority to create exposure.
        return (not row or bool(row['buy_paused']) or
                str(row['cycle_generation']) != str(symbol.get('cycle_generation')))

    def _set_buy_policy(self, command, paused):
        with self.database.connect() as connection:
            row = connection.execute(
                'SELECT * FROM grid_run_symbols WHERE run_id = %s AND symbol = %s FOR UPDATE',
                (command['run_id'], command['symbol']),
            ).fetchone()
            if not row or row['status'] != 'RUNNING':
                raise ValueError('The BUY pause is available only for a running Grid.')
            assert_policy_command(row, command)
            if row.get('buy_policy_applied_command_id') == command['id']:
                return True
            if not paused and row['buy_pause_state'] != 'PAUSED':
                raise ValueError('First, wait for the confirmed cancellation of BUY.')
            if row.get('buy_pause_command_id') and row['buy_pause_command_id'] != command['id']:
                raise ValueError('The previous pause command is still running.')
            if paused:
                connection.execute(
                    "UPDATE grid_run_symbols SET buy_paused = true, buy_pause_origin = 'MANUAL', "
                    "buy_pause_state = CASE WHEN buy_pause_state='PAUSED' THEN 'PAUSED' ELSE 'PAUSING' END, "
                    'buy_pause_command_id = %s, buy_pause_error = NULL, updated_at = now() '
                    'WHERE run_id = %s AND symbol = %s',
                    (command['id'], row['run_id'], row['symbol']),
                )
        if paused:
            # The persisted gate precedes every exchange cancellation. Monitor
            # recovers PROCESSING commands after restarts and transient failures.
            return False
        self._assert_new_live_exposure_enabled(row['run_id'])
        with self._client(str(command['user_id']), run_id=str(row['run_id'])) as client:
            positions = client.position(row['symbol']).get('list') or []
            if not any(p.get('symbol') == row['symbol'] and p.get('side') == 'Buy'
                       and str(p.get('positionIdx')) == '0'
                       and Decimal(str(p.get('size') or '0')) > ZERO for p in positions):
                raise ValueError('The position is already closed: a new Market entry is not created when BUY is continued.')
        with self.database.connect() as connection:
            fresh = connection.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s FOR UPDATE',
                (row['run_id'], row['symbol'])).fetchone()
            if not fresh:
                raise ValueError('Grid no longer exists')
            assert_policy_command(fresh, command)
            blocked = connection.execute('''SELECT id FROM grid_commands WHERE run_id=%s
                AND (symbol=%s OR symbol IS NULL) AND command IN
                ('STOP_ALL','STOP_SYMBOL','CLOSE_POSITION','KEEP_POSITION','RESTART_SYMBOL')
                AND status IN ('PENDING','PROCESSING') LIMIT 1''',
                (row['run_id'], row['symbol'])).fetchone()
            if blocked:
                raise ValueError('Stopping or changing the Grid state has priority over BUY resume.')
            current = connection.execute(
                "UPDATE grid_run_symbols SET buy_paused = false, buy_pause_state = 'ACTIVE', "
                "buy_pause_origin = 'NONE', auto_buy_enabled = false, auto_buy_generation = NULL, "
                'buy_policy_applied_command_id = %s, '
                'buy_pause_error = NULL, updated_at = now() WHERE run_id = %s AND symbol = %s '
                "AND status = 'RUNNING' AND buy_pause_state = 'PAUSED' RETURNING symbol",
                (command['id'], row['run_id'], row['symbol']),
            ).fetchone()
            if not current:
                raise ValueError('The state of the Grid has changed; continuation canceled.')
            connection.execute(
                "UPDATE grid_orders SET status = 'WAITING_POST_ONLY', updated_at = now() "
                "WHERE run_id = %s AND symbol = %s AND cycle_number = %s AND status = 'BUY_PAUSED'",
                (row['run_id'], row['symbol'], row['cycle_number']),
            )
        return True

    def _supervise_buy_pause(self, client, symbol):
        if not symbol.get('buy_paused'):
            return
        try:
            self._confirm_buy_pause(client, symbol)
        except Exception as exc:
            # Cancellation uncertainty must not remove SELL/TP supervision or
            # turn a protected, open symbol into terminal ERROR.
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE grid_run_symbols SET buy_pause_state = 'PAUSING', buy_pause_error = %s, "
                    'updated_at = now() WHERE run_id = %s AND symbol = %s AND buy_paused',
                    (str(exc), symbol['run_id'], symbol['symbol']),
                )

    def _pause_one_buy(self, client, order, replacement_status='BUY_PAUSED'):
        # the tail freeze reuses this exact cancel-with-proof; its
        # replacement waits as WAITING_POST_ONLY on the same level, price and lot.
        if order['status'] == 'WAITING_POST_ONLY' and not order.get('exchange_order_id'):
            self._mark_order(str(order['id']), replacement_status)
            return
        rows = client.order_history(order['symbol'], order_link_id=order['order_link_id']).get('list') or []
        if not rows:
            # Bybit history may omit a still-open New order. Its exact fresh
            # open-order identity authorizes cancellation, never confirmation.
            rows = client.open_orders_for_symbol(order['symbol']).get('list') or []
        fact, filled = exact_buy_fact(order, rows)
        if fact['orderStatus'] not in {'Filled', 'Cancelled', 'Rejected', 'Deactivated'}:
            self._mark_order(str(order['id']), 'PAUSE_CANCEL_REQUESTED')
            client.cancel_order(order['symbol'], order_id=str(fact['orderId']))
            rows = client.order_history(order['symbol'], order_link_id=order['order_link_id']).get('list') or []
            fact, filled = exact_buy_fact(order, rows)
        if fact['orderStatus'] not in {'Filled', 'Cancelled', 'Rejected', 'Deactivated'}:
            raise ValueError('The exchange has not yet confirmed the cancellation of BUY.')
        if fact['orderStatus'] == 'Filled' and filled != order['quantity']:
            raise ValueError('Full execution of BUY is not confirmed by volume.')
        remainder = order['quantity'] - filled
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE grid_orders SET status = %s, executed_quantity = %s, exchange_order_id = %s, "
                'updated_at = now() WHERE id = %s',
                ('FILLED' if remainder == ZERO else 'BUY_PAUSE_CANCELLED', filled, fact['orderId'], order['id']),
            )
            if remainder > ZERO:
                connection.execute(
                    'INSERT INTO grid_orders (id, run_id, symbol, cycle_number, level_index, '
                    'order_link_id, role, side, order_type, price, quantity, status, reduce_only, '
                    'post_only, paired_order_id, pause_replaces_id, response_price, extra_buy_batch_id, shift_response_price, manual_price, source_fill_quantity, cell_min_net_usdt, buy_reentry_quote) '
                    "SELECT %s, run_id, symbol, cycle_number, level_index, %s, role, side, order_type, "
                    "price, %s, %s, reduce_only, post_only, paired_order_id, id, response_price, extra_buy_batch_id, shift_response_price, manual_price, source_fill_quantity, cell_min_net_usdt, buy_reentry_quote "
                    'FROM grid_orders WHERE id = %s ON CONFLICT (pause_replaces_id) '
                    'WHERE pause_replaces_id IS NOT NULL DO NOTHING',
                    (str(uuid.uuid4()), self._link(order['run_id'], order['symbol'], order['cycle_number'],
                     'B', order['level_index']), remainder, replacement_status, order['id']),
                )

    def _confirm_buy_pause(self, client, symbol):
        with self.database.connect() as connection:
            orders = connection.execute(
                "SELECT * FROM grid_orders WHERE run_id = %s AND symbol = %s AND cycle_number = %s "
                "AND role = 'CELL_BUY' AND status IN ('SUBMITTED', 'NEW', 'PARTIALLY_FILLED', "
                "'SUBMISSION_UNCERTAIN', 'WAITING_POST_ONLY', 'PAUSE_CANCEL_REQUESTED') ORDER BY created_at",
                (symbol['run_id'], symbol['symbol'], symbol['cycle_number']),
            ).fetchall()
        errors = []
        for order in orders:
            try:
                self._pause_one_buy(client, order)
            except Exception as exc:
                errors.append(str(exc))
        # Closed BUYs whose processing was interrupted still need a SELL. Pair
        # idempotency in _place_cell prevents duplicate closing intentions.
        with self.database.connect() as connection:
            fills = connection.execute(
                "SELECT o.* FROM grid_orders o WHERE run_id = %s AND symbol = %s AND cycle_number = %s "
                "AND role = 'CELL_BUY' AND status IN ('FILLED', 'BUY_PAUSE_CANCELLED') "
                'AND COALESCE(executed_quantity, quantity) > 0 '
                'AND NOT EXISTS (SELECT 1 FROM grid_orders s WHERE s.paired_order_id = o.id)',
                (symbol['run_id'], symbol['symbol'], symbol['cycle_number']),
            ).fetchall()
            levels = {r['level_index']: r['price'] for r in connection.execute(
                'SELECT level_index, price FROM grid_levels WHERE run_id = %s AND symbol = %s',
                (symbol['run_id'], symbol['symbol']),
            ).fetchall()}
        for order in fills:
            quantity = order.get('executed_quantity')
            if quantity is None:
                quantity = order['quantity']
            self._place_cell(client, dict(symbol, quantity_per_cell=quantity), side='Sell',
                             level_index=order['level_index'] + 1, price=levels[order['level_index'] + 1],
                             paired_order_id=str(order['id']))
        opened = client.open_orders_for_symbol(symbol['symbol']).get('list') or []
        with self.database.connect() as connection:
            owned = connection.execute(
                "SELECT exchange_order_id, order_link_id FROM grid_orders WHERE run_id = %s "
                "AND symbol = %s AND cycle_number = %s AND role = 'CELL_BUY'",
                (symbol['run_id'], symbol['symbol'], symbol['cycle_number']),
            ).fetchall()
        ids = {str(o['exchange_order_id']) for o in owned if o['exchange_order_id']}
        links = {o['order_link_id'] for o in owned}
        if errors:
            raise ValueError('; '.join(dict.fromkeys(errors)))
        if any(o.get('side') == 'Buy' and (str(o.get('orderId')) in ids or o.get('orderLinkId') in links)
               for o in opened):
            raise ValueError('In the latest snapshot of the exchange, Grid BUY remains.')
        with self.database.connect() as connection:
            current = connection.execute(
                "UPDATE grid_run_symbols SET buy_pause_state = 'PAUSED', buy_pause_error = NULL, "
                'buy_pause_command_id = NULL, updated_at = now() WHERE run_id = %s AND symbol = %s '
                'AND buy_paused AND cycle_generation=%s AND buy_policy_revision=%s RETURNING symbol',
                (symbol['run_id'], symbol['symbol'], symbol['cycle_generation'], symbol['buy_policy_revision']),
            ).fetchone()
            if current and symbol.get('buy_pause_command_id'):
                connection.execute(
                    "UPDATE grid_commands SET status = 'DONE', error_text = NULL, processed_at = now() WHERE id = %s",
                    (symbol['buy_pause_command_id'],),
                )
