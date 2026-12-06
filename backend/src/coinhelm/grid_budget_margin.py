"""One-way, once-per-cycle allocation of unused Binance Grid budget."""
from decimal import Decimal, ROUND_DOWN
from .grid_geometry import buy_count, inventory_cap

ZERO = Decimal('0')


def number(value):
    result = Decimal(str(value))
    if not result.is_finite() or result < ZERO:
        raise ValueError('Unconfirmed data for margin budget allocation.')
    return result


def remaining_intent(symbol, order):
    if order.get('trading_retired') or order.get('manual_cancelled') or order['status']=='BUY_TRAIL_CANCELLED':
        return ZERO
    quantity = number(order['quantity'])
    if not symbol.get('partial_buy_sells_enabled'):
        return quantity
    filled = quantity if order['status']=='FILLED' else number(order.get('executed_quantity') or ZERO)
    if filled>quantity:
        raise ValueError('The filled BUY quantity exceeds the intended quantity.')
    return quantity-filled


def original_buy_intentions(symbol, levels, orders):
    orders = [o for o in orders if not o.get('trading_retired')]
    extra_orders = [o for o in orders if o.get('extra_buy_batch_id')]
    orders = [o for o in orders if not o.get('extra_buy_batch_id')]
    quantity = number(symbol['quantity_per_cell'])
    filled = {o['level_index'] for o in orders if o['role']=='CELL_BUY'
              and o.get('paired_order_id') is None and o['status']=='FILLED'}
    total_notional = total_quantity = ZERO
    replaced = {str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
    for level in levels:
        if level['level_index']>=buy_count(symbol):
            continue
        retired = any(o['role']=='CELL_BUY' and o.get('paired_order_id') is None
                      and o.get('level_index')==level['level_index'] and (o.get('manual_cancelled') or o['status']=='BUY_TRAIL_CANCELLED') for o in orders)
        if not symbol.get('partial_buy_sells_enabled'):
            remaining = ZERO if level['level_index'] in filled or retired else quantity
        else:
            original = [o for o in orders if o['role']=='CELL_BUY' and not o.get('paired_order_id')
                        and o.get('level_index')==level['level_index']]
            current = [o for o in original if str(o.get('id')) not in replaced and o['status']!='POST_ONLY_REPLACED']
            remaining = sum((remaining_intent(symbol,o) for o in current),ZERO) if original else quantity
        total_quantity += remaining
        if symbol.get('partial_buy_sells_enabled') and original and any(o.get('response_price') is not None or o.get('manual_price') for o in current):
            total_notional += sum((remaining_intent(symbol,o)*number(o['price']) for o in current),ZERO)
        else:
            total_notional += remaining*number(level['price'])
    from .grid_budget_rebalance import PENDING_BUYS
    replaced_extra = {str(o['pause_replaces_id']) for o in extra_orders if o.get('pause_replaces_id')}
    for order in extra_orders:
        if (order['status'] in PENDING_BUYS or order['status']=='EXTRA_BUY_READY') and str(order['id']) not in replaced_extra:
            remaining = remaining_intent(symbol, order)
            total_quantity += remaining
            total_notional += remaining*number(order['price'])
    return total_notional,total_quantity


def allocation_quote(symbol, position, levels, orders, *, extra_margin=ZERO, additional_buy_notional=ZERO, maximum_position_quantity=ZERO):
    budget = number(symbol['investment_usdt']) + number(extra_margin)
    leverage = number(symbol['leverage'])
    quantity = number(symbol['quantity_per_cell'])
    size = number(position['size'])
    if leverage <= ZERO or quantity <= ZERO or size <= ZERO:
        raise ValueError('Budget distribution requires an open position and confirmed leverage.')
    if position.get('side') != 'Buy' or number(position['leverage']) != leverage:
        raise ValueError('The leverage or direction of the position has changed; budget review required.')
    wallet = number(position['isolatedWallet'])
    # Filled original BUYs no longer need their original reservation. Cancelled
    # or waiting intentions retain reserve (including manual BUY pause/resume).
    pending_notional,_ = original_buy_intentions(symbol,levels,orders)
    pending_notional += number(additional_buy_notional)
    reserve = max(pending_notional / leverage, number(position['openOrderInitialMargin']))
    # Fee reserve is an engineering assumption using the frozen exchange rate,
    # not a hidden percentage of the budget. All planned inventory may close.
    maximum_size = max(inventory_cap(symbol), number(maximum_position_quantity))
    closing_price = max(number(symbol['take_profit_price']), number(position['avgPrice']),
                        number(position['markPrice']))
    buy_notional = max(pending_notional, reserve * leverage)
    fees = number(symbol['taker_fee_rate']) * (buy_notional + max(size, maximum_size) * closing_price)
    amount = max(ZERO, budget - wallet - reserve - fees).quantize(Decimal('.0001'), rounding=ROUND_DOWN)
    from .trading_budget import balanced_long, capital_required
    if balanced_long(symbol):
        # Both adapters keep spare cash liquid. Native IM already funds the
        # position; future order IM must not be parked in its wallet as well.
        if capital_required(wallet,reserve,fees) > budget:
            raise ValueError('Position collateral, BUY reserve and fees exceed Grid\'s budget.')
        amount = ZERO
    return dict(amount=amount, wallet=wallet, buy_reserve=reserve, fee_reserve=fees)


def allocate_budget_margin(database, client, symbol, *, position=None):
    """Caller holds the run advisory lock. Uncertain writes are NEVER replayed."""
    if not symbol.get('budget_margin_enabled'):
        return
    if getattr(client, 'exchange', '') == 'BYBIT':
        from .grid_flexible_cash import initialize_bybit_budget
        return initialize_bybit_budget(database, client, symbol, position)
    if getattr(client, 'exchange', '') != 'BINANCE':
        return
    from .grid_sell_reseed import pending_account
    if pending_account(database, symbol):
        return 'SELL_RESEED_PENDING'
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with database.connect() as db:
        existing = db.execute('SELECT * FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchone()
    if existing and symbol.get('reserve_first'):
        return existing['status']
    if existing:
        # Persist-before-write means even a crash immediately before HTTP cannot
        # authorize another transfer; the unresolved intent stays visible.
        if existing['status'] in {'CONFIRMED', 'NOT_REQUIRED'} and symbol.get('budget_margin_rebalance_enabled'):
            from .grid_budget_rebalance import rebalance_budget_margin
            return rebalance_budget_margin(database, client, symbol, existing, position=position)
        return existing['status']
    if client.symbol_margin_mode(symbol['symbol']) != 'ISOLATED_MARGIN':
        return
    if position is None:
        positions = client.position(symbol['symbol']).get('list') or []
        position = next((p for p in positions if p['symbol'] == symbol['symbol'] and number(p['size']) > ZERO), None)
    if not position:
        return
    with database.connect() as db:
        levels = db.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s', scope[:2]).fetchall()
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchall()
    if len(levels) != symbol['grid_count'] + 1:
        raise ValueError('Incomplete grid: the margin budget has not been allocated.')
    started = symbol['started_at']
    additions = client.position_margin_additions(symbol['symbol'], int(started.timestamp() * 1000))
    extra_margin = number(additions['amount'])
    if symbol.get('reserve_first'):
        from .grid_startup_reserve import confirmed_amount
        extra_margin=max(ZERO,extra_margin-confirmed_amount(database,symbol))
    quote = allocation_quote(symbol, position, levels, orders, extra_margin=extra_margin)
    wallet = client.wallet_balance()
    coin = next((c for a in wallet.get('list', []) for c in a.get('coin', []) if c.get('coin') == 'USDT'), None)
    available = number((coin or {})['availableBalance']) - number(wallet.get('coinhelmNeutralReserveUsdt', '0'))
    unreserved_buys = max(ZERO, quote['buy_reserve'] - number(position['openOrderInitialMargin']))
    if quote['amount'] + quote['fee_reserve'] + unreserved_buys > available:
        raise ValueError('Insufficient available USDT to allocate the Grid budget; reserves for other strategies are not used.')
    status = 'SUBMITTING' if quote['amount'] > ZERO else 'NOT_REQUIRED'
    with database.connect() as db:
        claimed = db.execute('''INSERT INTO grid_budget_margin_allocations
            (run_id,symbol,cycle_number,status,amount_usdt,wallet_before_usdt,buy_reserve_usdt,fee_reserve_usdt,extra_before_usdt)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING run_id''',
            (*scope,status,quote['amount'],quote['wallet'],quote['buy_reserve'],quote['fee_reserve'],extra_margin)).fetchone()
    if not claimed:
        return 'SUBMITTING'
    if status == 'NOT_REQUIRED':
        return status
    try:
        client.add_margin(symbol['symbol'], format(quote['amount'], 'f'))
    except Exception as exc:
        status = 'REJECTED' if getattr(exc, 'rejected', False) else 'UNCERTAIN'
        with database.connect() as db:
            db.execute('UPDATE grid_budget_margin_allocations SET status=%s,error_text=%s,updated_at=now() WHERE run_id=%s AND symbol=%s AND cycle_number=%s', (status,str(exc),*scope))
        return status
    with database.connect() as db:
        db.execute("UPDATE grid_budget_margin_allocations SET status='CONFIRMED',updated_at=now() WHERE run_id=%s AND symbol=%s AND cycle_number=%s",scope)
    return 'CONFIRMED'
