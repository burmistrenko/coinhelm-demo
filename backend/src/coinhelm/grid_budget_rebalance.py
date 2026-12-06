"""Recycle confirmed Grid collateral without increasing its capital budget.

Caller holds the run advisory lock. Each intent is committed before the write;
no ambiguous request is replayed. Complete exchange cash/inventory proofs are
required, rather than inferring released capital from a position-size decrease.
"""
import hashlib
import json
from decimal import Decimal

from psycopg.types.json import Jsonb

from .grid_budget_margin import allocation_quote, number, ZERO, original_buy_intentions, remaining_intent
from .grid_geometry import buy_count
from .grid_fee_valuation import fee_valuation
from .grid_protective_capital import protective_totals, CAPITAL_POLICY

BLOCKED = {'SUBMITTING', 'UNCERTAIN', 'REJECTED'}
PENDING_BUYS = {'SUBMITTED', 'NEW', 'PARTIALLY_FILLED', 'WAITING_POST_ONLY',
                'SUBMISSION_UNCERTAIN', 'CANCEL_REQUESTED', 'BUY_PAUSED', 'BUY_PAUSE_CANCELLED',
                'BUY_TRAIL_CANCEL_REQUESTED'}


def signed(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError('Invalid exchange cash-flow record.')
    return result


def fingerprint(position):
    if 'updatedTime' in position:
        return {key: str(position.get(key, '')) for key in
                ('size', 'avgPrice', 'side', 'leverage', 'positionIdx', 'updatedTime', 'seq')}
    return {key: str(position.get(key, '')) for key in
            ('size', 'avgPrice', 'isolatedWallet', 'side', 'leverage', 'positionIdx', 'updateTime')}


def capital_proof(symbol, position, executions, margin_history, owned_orders, automatic_total, *, client=None, authorized_returns=(), manual_return_total=ZERO):
    """Actual owned exchange PnL/fees/funding; unknown values fail closed."""
    if position.get('side') != 'Buy' or str(position.get('positionIdx')) != '0':
        raise ValueError('Distribution requires a confirmed one-way LONG position.')
    identities = {str(o['exchange_order_id']) for o in owned_orders if o.get('exchange_order_id')}
    entries = {str(o['exchange_order_id']) for o in owned_orders if o['role']=='ENTRY' and o.get('exchange_order_id')}
    quantity = ZERO
    gross = ZERO
    fees = ZERO
    entry_quantity = ZERO
    seen = set()
    for fill in executions:
        if (fill.get('symbol') != symbol['symbol'] or str(fill.get('orderId')) not in identities
                or fill.get('positionSide') != 'BOTH'):
            raise ValueError('There is an extraneous execution in the history of the cycle.')
        identity = str(fill['id'])
        if identity in seen:
            raise ValueError('Duplicate fill record during cash-flow reconciliation.')
        seen.add(identity)
        qty = number(fill['qty'])
        if qty <= ZERO or fill.get('side') not in {'BUY','SELL'}:
            raise ValueError('Incorrect execution of the cycle.')
        quantity += qty if fill['side']=='BUY' else -qty
        if str(fill['orderId']) in entries:
            if fill['side'] != 'BUY':
                raise ValueError('Unconfirmed initial entry.')
            entry_quantity += qty
        gross += signed(fill['realizedPnl'])
    if entry_quantity != number(symbol['initial_market_quantity']) or quantity != number(position['size']):
        raise ValueError('The cycle executions do not match the current position volume.')
    fees, fee_basis = fee_valuation(executions, client)
    wallet_sum = ZERO
    user_adjustments = ZERO
    funding = ZERO
    returns = {(int(v['time']), signed(v['amount'])) for v in authorized_returns}
    used_returns = set()
    for row in margin_history:
        if row.get('symbol') != symbol['symbol'] or row.get('asset') != 'USDT' or row.get('positionSide') != 'BOTH':
            raise ValueError('The margin history refers to a different position.')
        amount = signed(row['amount'])
        if row.get('type') not in {1,2} or (row['type']==1 and amount < ZERO) or (row['type']==2 and amount > ZERO):
            raise ValueError('Incorrect direction of margin change.')
        kind = row.get('deltaType')
        if kind == 'USER_ADJUST':
            if amount < ZERO:
                key = (int(row['time']),amount)
                if key not in returns or key in used_returns:
                    raise ValueError('After an unconfirmed decrease in margin, a review is required.')
                used_returns.add(key)
            user_adjustments += amount
        elif kind == 'FUNDING_FEE':
            funding += amount
        elif kind != 'TRADE':
            raise ValueError('Unknown reason for margin change.')
        wallet_sum += amount
    if used_returns != returns:
        raise ValueError('The exchange has not confirmed all budget returns needed to restore SELL orders.')
    if wallet_sum != number(position['isolatedWallet']):
        raise ValueError('The full history of the margin does not yet match with the isolated wallet.')
    extra = user_adjustments - number(automatic_total)
    if extra < -number(manual_return_total):
        raise ValueError('History does not confirm all automatic transfers.')
    net = gross - fees + funding
    # Positive realized cash is left outside the original budget. Negative cash
    # reduces capital; another position's balance never replenishes a loss.
    from .grid_geometry import extra_capital
    allocated_free = number(extra_capital(symbol).get('freeUsdt', 0))
    capital = max(ZERO, number(symbol['investment_usdt']) + extra + allocated_free + min(ZERO, net))
    return dict(capital=capital, actual_gross=gross, actual_fees=fees,
                actual_funding=funding, actual_net=net, external_additions=extra,
                automatic_total=number(automatic_total), wallet_sum=wallet_sum,
                fee_valuation=fee_basis)


def rebalance_budget_margin(database, client, symbol, initial, *, position=None, dry_run=False):
    if getattr(client, 'exchange', '') == 'BYBIT':
        from .grid_flexible_cash import bybit_cash_proof
        return bybit_cash_proof(database, client, symbol, position) if dry_run else 'NOT_REQUIRED'
    from .trading_budget import balanced_long
    if balanced_long(symbol) and not dry_run:
        # Cash remains available for opening BUYs; protective 3% auto-margin
        # is supervised separately. Do not allocate spare cash to collateral.
        return 'NOT_REQUIRED'
    if not dry_run:
        from .grid_sell_reseed import pending_account
        if pending_account(database, symbol):
            return 'SELL_RESEED_PENDING'
    scope = (symbol['run_id'], symbol['symbol'], symbol['cycle_number'])
    with database.connect() as db:
        previous = db.execute('SELECT * FROM grid_budget_margin_rebalances WHERE run_id=%s AND symbol=%s AND cycle_number=%s ORDER BY id DESC LIMIT 1', scope).fetchone()
        total_row = db.execute("SELECT COALESCE(sum(amount_usdt),0) AS total FROM grid_budget_margin_rebalances WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status='CONFIRMED'", scope).fetchone()
    if previous and previous['status'] in BLOCKED:
        return previous['status']
    if symbol.get('status') not in {'STARTING','RUNNING'}:
        return
    if position is None:
        position = next((p for p in client.position(symbol['symbol']).get('list', []) if number(p['size'])>ZERO), None)
    if not position or number(position['size']) <= ZERO:
        return
    observed = fingerprint(position)
    if not dry_run and previous and previous['proof'].get('capitalPolicy') == CAPITAL_POLICY and previous['proof'].get('expectedPosition') == observed:
        return previous['status']
    if client.symbol_margin_mode(symbol['symbol']) != 'ISOLATED_MARGIN':
        return
    with database.connect() as db:
        levels = db.execute('SELECT level_index,price FROM grid_levels WHERE run_id=%s AND symbol=%s', scope[:2]).fetchall()
        orders = db.execute('SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchall()
    if len(levels) != int(symbol['grid_count']) + 1:
        raise ValueError('Incomplete saved cycle levels.')
    if symbol.get('restoration_state'):
        from .grid_inventory import orders_with_pair_sells
        orders = orders_with_pair_sells(database, symbol, orders)
    entries = [o for o in orders if o['role']=='ENTRY']
    if len(entries) != 1 or not entries[0].get('exchange_order_id') or not entries[0].get('order_link_id'):
        raise ValueError('There is no exact starting order for the cycle.')
    entry = entries[0]
    facts = client.order_history(symbol['symbol'], order_link_id=entry['order_link_id']).get('list') or []
    matches = [o for o in facts if str(o.get('orderId'))==str(entry['exchange_order_id'])
               and o.get('orderLinkId')==entry['order_link_id'] and o.get('symbol')==symbol['symbol']
               and o.get('side')=='Buy' and o.get('orderStatus')=='Filled']
    if len(matches) != 1 or number(matches[0]['cumExecQty']) != number(symbol['initial_market_quantity']):
        raise ValueError('The initial entry of the cycle is not confirmed by the exchange.')
    start = int(matches[0]['createdTime'])
    end = client._clock_ms()
    trades = client.execution_history_window(symbol['symbol'], start_ms=start, end_ms=end)
    history = client.position_margin_history_window(symbol['symbol'], start_ms=start, end_ms=end)
    if trades.get('historyComplete') is not True or history.get('historyComplete') is not True:
        raise ValueError('Incomplete monetary history of the cycle.')
    fresh = next((p for p in client.position(symbol['symbol']).get('list', []) if number(p['size'])>ZERO), None)
    if not fresh or fingerprint(fresh) != observed or int(fresh.get('updateTime') or 0)>end:
        raise ValueError('The position is changing during budget reconciliation; awaiting the next snapshot.')
    with database.connect() as db:
        guard_transfers = db.execute('SELECT status,amount_usdt FROM grid_auto_margin_transfers WHERE run_id=%s AND symbol=%s AND cycle_number=%s', scope).fetchall()
        protected_reseeds = db.execute('''SELECT proof FROM grid_sell_reseeds
            WHERE run_id=%s AND symbol=%s AND cycle_generation=%s
              AND proof->'marginProtection'->>'confirmed'='true' ''',
            (*scope[:2],symbol['cycle_generation'])).fetchall()
    if any(r['status'] in {'SUBMITTING','UNCERTAIN','ACCEPTED'} for r in guard_transfers):
        raise ValueError('Protective margin top-up has not yet been confirmed; the budget is not redistributed.')
    protection = protective_totals(guard_transfers, protected_reseeds)
    budget_automatic = (number(initial['amount_usdt']) if initial['status']=='CONFIRMED' else ZERO) + number(total_row['total'])
    if symbol.get('reserve_first'):
        from .grid_startup_reserve import confirmed_amount
        budget_automatic+=confirmed_amount(database,symbol)
    automatic = budget_automatic + protection['total']
    authorized_returns = []
    if symbol.get('adaptive_ladder_enabled') or symbol.get('sell_strategy') == 'SOURCE_PAIRS_V1':
        with database.connect() as db:
            releases = db.execute("""SELECT proof FROM grid_budget_margin_rebalances
                WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status='CONFIRMED'
                AND amount_usdt<0 AND proof->>'kind'='INVENTORY_RESTORE_RELEASE'""",scope).fetchall()
        authorized_returns = [v['proof']['confirmedReturn'] for v in releases]
    with database.connect() as db:
        manual_returns=db.execute('''SELECT proof FROM grid_margin_returns WHERE run_id=%s AND symbol=%s AND cycle_generation=%s AND status='DONE' ''',
            (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchall()
    authorized_returns += [r['proof']['confirmedReturn'] for r in manual_returns]
    proof = capital_proof(symbol, fresh, trades['list'], history['list'], orders, automatic,
                          client=client, authorized_returns=authorized_returns,
                          manual_return_total=sum((-signed(r['proof']['confirmedReturn']['amount']) for r in manual_returns),ZERO))
    proof.update(capitalPolicy=CAPITAL_POLICY, budgetAutomaticUsdt=budget_automatic,
                 protectiveMarginUsdt=protection['total'], protectiveGuardUsdt=protection['guard'],
                 protectiveReseedUsdt=protection['reseed'])
    # Keep paired BUY intentions as well as original unfilled BUYs, including
    # waiting/paused intentions not yet represented by exchange open-order IM.
    replaced = {str(o['pause_replaces_id']) for o in orders if o.get('pause_replaces_id')}
    paired = [o for o in orders if o['role']=='CELL_BUY' and o.get('paired_order_id') and o['status'] in PENDING_BUYS
              and (not symbol.get('partial_buy_sells_enabled') or str(o.get('id')) not in replaced)]
    extra_notional = sum((remaining_intent(symbol,o)*number(o['price']) for o in paired), ZERO)
    _,pending_quantity = original_buy_intentions(symbol,levels,orders)
    maximum_size = number(fresh['size']) + pending_quantity + sum((remaining_intent(symbol,o) for o in paired), ZERO)
    quote = allocation_quote({**symbol, 'investment_usdt':proof['capital']}, fresh, levels, orders,
                             additional_buy_notional=extra_notional, maximum_position_quantity=maximum_size)
    wallet = client.wallet_balance()
    usdt = next((c for a in wallet.get('list', []) for c in a.get('coin', []) if c.get('coin')=='USDT'), None)
    unreserved = max(ZERO, quote['buy_reserve']-number(fresh['openOrderInitialMargin']))
    if not dry_run and quote['amount']+quote['fee_reserve']+unreserved > number((usdt or {})['availableBalance']) - number(wallet.get('coinhelmNeutralReserveUsdt', '0')):
        raise ValueError('Free USDT does not cover the transfer and remaining reserves.')
    # Verify again immediately before persisting a transfer intent. This also
    # catches the current full/partial fill and cancellation race after wallet GET.
    final = next((p for p in client.position(symbol['symbol']).get('list', []) if number(p['size'])>ZERO), None)
    if not final or fingerprint(final) != observed:
        raise ValueError('The position changed before the margin transfer.')
    key = hashlib.sha256(json.dumps(dict(position=observed,capitalPolicy=CAPITAL_POLICY), sort_keys=True).encode()).hexdigest()
    expected = {**observed, 'isolatedWallet':str(number(fresh['isolatedWallet'])+quote['amount'])}
    # Decimal strings are normalized to exchange 8-place wallet precision.
    expected['isolatedWallet'] = format(number(expected['isolatedWallet']), '.8f')
    proof.update(quote, start_ms=start, end_ms=end, beforePosition=observed, expectedPosition=expected)
    if dry_run:
        return json.loads(json.dumps(proof,default=str))
    status = 'SUBMITTING' if quote['amount']>ZERO else 'NOT_REQUIRED'
    if status=='NOT_REQUIRED':
        proof['expectedPosition'] = observed
    with database.connect() as db:
        claimed = db.execute('''INSERT INTO grid_budget_margin_rebalances
            (run_id,symbol,cycle_number,snapshot_key,status,amount_usdt,proof)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id''',
            (*scope,key,status,quote['amount'],Jsonb(json.loads(json.dumps(proof,default=str))))).fetchone()
    if not claimed:
        return 'SUBMITTING'
    if status=='NOT_REQUIRED':
        return status
    try:
        client.add_margin(symbol['symbol'], format(quote['amount'],'f'))
    except Exception as exc:
        status = 'REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN'
        with database.connect() as db:
            db.execute('UPDATE grid_budget_margin_rebalances SET status=%s,error_text=%s,updated_at=now() WHERE id=%s', (status,str(exc),claimed['id']))
        return status
    with database.connect() as db:
        db.execute("UPDATE grid_budget_margin_rebalances SET status='CONFIRMED',updated_at=now() WHERE id=%s", (claimed['id'],))
    return 'CONFIRMED'
