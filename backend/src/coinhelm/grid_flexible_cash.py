"""Exchange facts for shared flexible Grid admission, never synthetic cash.

Bybit has no Binance isolated-wallet movement ledger. Its proof reserves native
initial margin plus all acknowledged CoinHelm additions conservatively. It never
credits unobserved direct additions, reallocates collateral, or authorizes a
margin return. A missing or ambiguous fact blocks new exposure.
"""
import json

from .exchange.bybit import account_margin_mode
from .grid_budget_margin import allocation_quote, number, original_buy_intentions, remaining_intent, ZERO
from .grid_budget_rebalance import fingerprint, PENDING_BUYS, signed
from .grid_ledger import Scope, normalize_execution
from .grid_working_economics import working_cycle_economics, _funding
from .multi_grid import _free_usdt


def margin_mode(client, symbol):
    if getattr(client, 'exchange', '') == 'BINANCE':
        return client.symbol_margin_mode(symbol)
    return account_margin_mode(client.account_info())


def available_usdt(client, wallet=None):
    wallet = client.wallet_balance() if wallet is None else wallet
    if getattr(client, 'exchange', '') == 'BINANCE':
        return _free_usdt(wallet, 'ISOLATED_MARGIN')
    mode = account_margin_mode(client.account_info())
    if mode != 'ISOLATED_MARGIN':
        raise ValueError('Flexible Grid requires recent confirmation of Bybit Isolated margin mode.')
    available = _free_usdt(wallet, mode)
    if available is None:
        raise ValueError('Bybit has not confirmed free USDT after all native reserves.')
    return max(ZERO, available)


def budget_position(client, position):
    if getattr(client, 'exchange', '') != 'BYBIT':
        return position
    # These are internal reservation inputs, NOT a claim that positionIM is an
    # isolated wallet. Native IM is refreshed; no deprecated positionBalance.
    if position.get('positionStatus', 'Normal') != 'Normal' or position.get('isReduceOnly') is True:
        raise ValueError('Bybit limited the position; a new increase in volume is prohibited.')
    im = number(position['positionIM'])
    if im <= ZERO:
        raise ValueError('Bybit has not confirmed the margin allocated to the position.')
    return dict(position, isolatedWallet=str(im), positionInitialMargin=str(im), openOrderInitialMargin='0')


def bybit_cash_proof(database, client, symbol, position=None):
    if symbol['status'] not in {'STARTING', 'ENTERING', 'RUNNING'}:
        raise ValueError('Cash reconciliation requires a running cycle.')
    if margin_mode(client, symbol['symbol']) != 'ISOLATED_MARGIN':
        raise ValueError('Flexible Grid requires Isolated margin.')
    if position is None:
        position = next((p for p in client.position(symbol['symbol'])['list'] if number(p['size']) > ZERO), None)
    if not position:
        raise ValueError('Bybit position is already closed or not yet confirmed; We are waiting for the cycle to be verified.')
    position = budget_position(client, position)
    observed = fingerprint(position)
    keys = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with database.connect() as c:
        run = c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s', (keys[0],)).fetchone()
        orders = c.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', keys).fetchall()
        levels = c.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s', keys[:2]).fetchall()
        transfers = c.execute('SELECT status,amount_usdt FROM grid_auto_margin_transfers WHERE run_id=%s AND symbol=%s AND cycle_number=%s', keys).fetchall()
        manual = c.execute("""SELECT margin_transfer_state AS status,amount_usdt FROM grid_commands
            WHERE run_id=%s AND symbol=%s AND command='ADD_MARGIN'
              AND created_at >= (SELECT min(created_at) FROM grid_orders
                  WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='ENTRY')""", (*keys[:2], *keys)).fetchall()
        uncertain = c.execute("""SELECT 1 FROM grid_budget_margin_rebalances WHERE run_id=%s AND symbol=%s AND cycle_number=%s
            AND status IN ('SUBMITTING','UNCERTAIN','REJECTED') LIMIT 1""", keys).fetchone()
        extra_batches = c.execute('''SELECT status,margin_confirmed,quote FROM grid_extra_buy_batches
            WHERE run_id=%s AND symbol=%s AND cycle_generation=%s''',
            (*keys[:2],symbol['cycle_generation'])).fetchall()
        restored = c.execute('SELECT margin_confirmed,proof FROM grid_restorations WHERE run_id=%s AND symbol=%s AND cycle_generation=%s',
                             (*keys[:2],symbol['cycle_generation'])).fetchall()
    if symbol.get('restoration_state'):
        from .grid_inventory import orders_with_pair_sells
        orders = orders_with_pair_sells(database, symbol, orders)
    if any(b['status'] not in {'QUOTED','DONE','ABORTED'} for b in extra_batches):
        raise ValueError('Extra BUY is awaiting confirmation of margin and orders.')
    if uncertain or any(r['status'] in {'SUBMITTING', 'UNCERTAIN'} for r in [*transfers, *manual]):
        raise ValueError('Margin change not confirmed; flexibility awaits reconciliation without resubmission.')
    if len(levels) != int(symbol['grid_count']) + 1:
        raise ValueError('Incomplete saved geometry.')
    scope = Scope('BYBIT', str(run['exchange_connection_id']), str(keys[0]), keys[1], int(keys[2]))
    end = client._clock_ms()
    cycle = dict(symbol, orders=orders)
    economics = working_cycle_economics(scope, cycle, client, end_ms=end)
    if economics['totalStatus'] != 'READY':
        raise ValueError('Bybit has not confirmed the full history of executions and monetary events of the cycle.')
    entry = next(o for o in orders if o['role'] == 'ENTRY')
    exact = [o for o in client.order_history(keys[1], order_link_id=entry['order_link_id'])['list']
             if str(o.get('orderId')) == str(entry['exchange_order_id']) and o.get('orderLinkId') == entry['order_link_id']
             and o.get('symbol') == keys[1] and o.get('side') == 'Buy' and o.get('orderStatus') == 'Filled'
             and number(o['cumExecQty']) == number(symbol['initial_market_quantity'])]
    if len(exact) != 1:
        raise ValueError('Bybit\'s initial entry is not exactly confirmed.')
    start = int(exact[0]['createdTime'])
    executions = client.execution_history_window(keys[1], start_ms=start, end_ms=end)
    if executions.get('historyComplete') is not True:
        raise ValueError('Incomplete history of Bybit executions.')
    unique = {}
    for row in executions['list']:
        e = normalize_execution(scope, row)
        if e.execution_id in unique:
            raise ValueError('Duplicate Bybit fill.')
        unique[e.execution_id] = e
    owned = {str(o['exchange_order_id']) for o in orders if o.get('exchange_order_id')}
    if any(e.order_id not in owned for e in unique.values()):
        raise ValueError('An unrelated fill was detected within the Bybit cycle.')
    quantity = sum((e.quantity if e.side == 'BUY' else -e.quantity for e in unique.values()), ZERO)
    if quantity != number(position['size']):
        raise ValueError('The fills do not match the volume of Bybit.')
    transactions = client.transaction_log_window(start_ms=start, end_ms=end)
    funding = _funding(scope, unique, transactions, start, end)
    gross = fees = net = ZERO
    seen_transactions = set()
    for r in transactions['list']:
        if r.get('symbol') != keys[1]:
            continue
        if r['id'] in seen_transactions:
            raise ValueError('Duplicate Bybit cash-flow event.')
        seen_transactions.add(r['id'])
        cash, fee = signed(r['cashFlow']), signed(r['fee'])
        f = signed(r.get('funding') or '0')
        change = signed(r['change'])
        if change != cash + f - fee:
            raise ValueError('The Bybit cash event does not match cashFlow + funding - fee.')
        gross += cash; fees += fee; net += change
    # Never use virtual pair profit, Mark PnL, or another symbol's cash.
    from .grid_geometry import extra_capital
    approved_margin = sum((number(b['quote']['marginUsdt']) for b in extra_batches if b['margin_confirmed']),ZERO)
    approved_margin += sum((number(r['proof']['quote']['marginUsdt']) for r in restored if r['margin_confirmed']), ZERO)
    # Protective reseed top-ups are collateral, never realized PnL. Retain them
    # even when the protected FOK was subsequently cancelled or aborted.
    with database.connect() as c:
        protected = c.execute('''SELECT proof FROM grid_sell_reseeds
            WHERE run_id=%s AND symbol=%s AND cycle_generation=%s
              AND proof->'marginProtection'->>'confirmed'='true' ''',
            (*keys[:2], symbol['cycle_generation'])).fetchall()
    from .grid_protective_capital import protective_totals, CAPITAL_POLICY
    protection = protective_totals(transfers, protected)
    approved_free = number(extra_capital(symbol).get('freeUsdt',0))
    with database.connect() as c:
        returned=c.execute("SELECT COALESCE(sum(amount_usdt),0) AS returned FROM grid_margin_returns WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='DONE'",(*keys[:2],symbol['cycle_generation'])).fetchone()
    capital = max(ZERO, number(symbol['investment_usdt']) + approved_margin + approved_free + min(ZERO, net) - number(returned['returned']))
    additions = sum((number(r['amount_usdt']) for r in [*transfers, *manual]
                     if r['status'] in {'ACCEPTED', 'CONFIRMED'}), ZERO)
    replaced = {str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
    paired = [o for o in orders if o['role']=='CELL_BUY' and o.get('paired_order_id')
              and o['status'] in PENDING_BUYS and str(o['id']) not in replaced]
    extra_notional = sum((remaining_intent(symbol, o) * number(o['price']) for o in paired), ZERO)
    _, original_qty = original_buy_intentions(symbol, levels, orders)
    pending_qty = original_qty + sum((remaining_intent(symbol,o) for o in paired), ZERO)
    fresh = next((p for p in client.position(keys[1])['list'] if number(p['size']) > ZERO), None)
    if not fresh or fingerprint(fresh) != observed or int(fresh['updatedTime']) > end:
        raise ValueError('Bybit\'s position changed during monetary reconciliation.')
    # Bybit IM follows Mark without a trade. Do not require a frozen market;
    # reserve the larger native IM across the snapshot instead.
    reserved_position = max(number(position['positionIM']), number(fresh['positionIM'])) + additions
    priced = dict(fresh, isolatedWallet=str(reserved_position), openOrderInitialMargin='0')
    quote = allocation_quote(symbol, priced, levels, orders, additional_buy_notional=extra_notional,
                             maximum_position_quantity=number(fresh['size']) + pending_qty)
    return json.loads(json.dumps(dict(quote, capital=capital, actual_net=net, actual_gross=gross,
        actual_fees=fees, actual_funding=funding, external_additions=ZERO,
        capitalPolicy=CAPITAL_POLICY, protectiveMarginUsdt=protection['total'],
        protectiveGuardUsdt=protection['guard'], protectiveReseedUsdt=protection['reseed'],
        cash_basis='BYBIT_EXACT_TRANSACTIONS_CONSERVATIVE_MARGIN_RESERVE', start_ms=start, end_ms=end), default=str))


def initialize_bybit_budget(database, client, symbol, position):
    # Unlike Binance, do not park every unused USDT in collateral: Bybit cannot
    # later prove an automatic collateral return through a native movement log.
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with database.connect() as c:
        existing = c.execute('SELECT status FROM grid_budget_margin_allocations WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchone()
    if existing:
        # This passive initialization authorizes no trade or transfer. Each new
        # flexible action still acquires a fresh complete cash proof independently.
        return existing['status']
    proof = bybit_cash_proof(database, client, symbol, position)
    with database.connect() as c:
        c.execute("""INSERT INTO grid_budget_margin_allocations(run_id,symbol,cycle_number,status,
            amount_usdt,wallet_before_usdt,buy_reserve_usdt,fee_reserve_usdt,extra_before_usdt)
            VALUES (%s,%s,%s,'NOT_REQUIRED',0,%s,%s,%s,0) ON CONFLICT DO NOTHING""",
            (symbol['run_id'], symbol['symbol'], symbol['cycle_number'], proof['wallet'], proof['buy_reserve'], proof['fee_reserve']))
    return 'NOT_REQUIRED'
