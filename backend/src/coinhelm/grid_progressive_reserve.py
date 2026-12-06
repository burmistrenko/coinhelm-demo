"""Versioned funding of the existing cash window, never a new cell count."""
from decimal import Decimal
from psycopg.types.json import Jsonb
from .trading_budget import amount
from .exchange.grid_margin import neutral_margin_collateral

POLICY = 'PROGRESSIVE_WINDOW_V1'
LEGACY = 'UPFRONT_FULL_RESERVE_V1'
ZERO = Decimal(0)


def enabled(value):
    proof = value.get('budgetSplit') or value.get('reserve_first') or value.get('reserveFirst') or {}
    return proof.get('allocationPolicy') == POLICY


def window(position, instrument, risk, proposal, taker, budget, *, resting=False, closing_check=None):
    from .grid_balanced_budget import window as fit
    try:
        result = fit(position,instrument,risk,proposal,taker,budget,closing_check=closing_check)
    except ValueError:
        # First prove current exposure. Unfunded future rungs get no credit.
        return fit(position,instrument,risk,[],taker,budget,allow_addition=True)
    if result['count'] or resting or not proposal or result.get('deferredCode') != 'EDGE_3':
        return result
    # The existing window is empty. Fund the smallest next prefix, rather than
    # recursively capitalizing the complete unfilled ladder on successive ticks.
    return fit(position,instrument,risk,proposal[:1],taker,budget,
               closing_check=closing_check,allow_addition=True)


def confirm_long(database, attempt, position):
    from .grid_startup_reserve import identity
    facts=attempt['facts']
    if (not position or identity(position)!=facts['positionIdentity'] or
            neutral_margin_collateral(facts['exchange'],position)-amount(facts['collateralBefore'])!=attempt['amount_usdt'] or
            Decimal(str(position.get('liqPrice') or '0'))>=Decimal(str(facts['positionBefore'].get('liqPrice') or '0'))):
        return False
    with database.connect() as db:
        db.execute("UPDATE grid_auto_margin_transfers SET status='CONFIRMED',updated_at=now() WHERE id=%s",(attempt['id'],))
    return True


def pending_long(database, client, symbol):
    scope=(symbol['run_id'],symbol['symbol'],symbol['cycle_number'])
    with database.connect() as db:
        row=db.execute("SELECT * FROM grid_auto_margin_transfers WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status IN ('SUBMITTING','UNCERTAIN','ACCEPTED') ORDER BY id DESC LIMIT 1",scope).fetchone()
    if not row:return False
    if row['facts'].get('source')!=POLICY:return True
    positions=client.position(symbol['symbol']).get('list') or []
    if len(positions)!=1 or not confirm_long(database,row,positions[0]):return True
    return False


def fund_long(worker,client,symbol,position,addition):
    """Account-serialized exact-delta journal; acceptance never admits an order."""
    from .grid_startup_reserve import identity
    from .grid_neutral import entry_account,require_entry
    from .grid_neutral_portfolio import spendable
    from .grid_operations import grid_operations
    from .multi_grid import _native_free_usdt
    scope=(symbol['run_id'],symbol['symbol'],symbol['cycle_number'])
    with worker.database.connect() as db:
        run=db.execute('SELECT * FROM grid_runs WHERE id=%s',(symbol['run_id'],)).fetchone()
        account=db.execute('SELECT id,user_id,exchange,trading_mode,live_trading_enabled,verification_status FROM exchange_connections WHERE id=%s',(run['exchange_connection_id'],)).fetchone()
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(account['id']),))
        require_entry(entry_account(db,run['exchange_connection_id'],lock=True))
        if account['exchange']!=client.exchange:raise ValueError('The account exchange changed before the top-up.')
        from .grid_flexible_cash import margin_mode
        if margin_mode(client,symbol['symbol'])!='ISOLATED_MARGIN':raise ValueError('The budget window requires Isolated margin.')
        current=db.execute("SELECT s.* FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id WHERE s.run_id=%s AND s.symbol=%s AND s.cycle_number=%s AND r.status IN ('STARTING','RUNNING') FOR SHARE OF s,r",scope).fetchone()
        if not current or current['status'] not in {'STARTING','ENTERING','RUNNING'} or not enabled(current):return False
        if amount(addition)<=ZERO:raise ValueError('The window top-up must be positive.')
        from .exchange.fee_evidence import require_fee
        from .trading_budget import grid_capital
        fee=require_fee(client,symbol['symbol'],account['trading_mode'])
        rate=max(amount(fee['takerFeeRate']),amount(fee['makerFeeRate']),amount(symbol['taker_fee_rate']))
        native=client.open_orders_for_symbol(symbol['symbol']).get('list')
        if not isinstance(native,list):raise ValueError('Orders have not been confirmed before the window top-up.')
        own={str(o['exchange_order_id']):o['order_link_id'] for o in db.execute("SELECT exchange_order_id,order_link_id FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND role='CELL_BUY'",scope).fetchall() if o['exchange_order_id']}
        opening_reserve=ZERO
        for order in native:
            if order.get('side')!='Buy':continue
            if own.get(str(order.get('orderId')))!=order.get('orderLinkId') or order.get('reduceOnly') is not False:
                raise ValueError('An unrelated opening order blocks the window top-up.')
            opening_reserve+=grid_capital(amount(order['price'])*amount(order['leavesQty']),symbol['leverage'],rate,rate)
        if neutral_margin_collateral(client.exchange,position)+addition+opening_reserve>amount(current['investment_usdt']):
            raise ValueError('The top-up and current orders exceed this grid’s budget.')
        if grid_operations(worker.database,str(account['user_id']),str(account['id'])):return False
        # Native free cash once; spendable() subtracts other strategies once.
        available=spendable(worker.database,account['id'],_native_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN'),client=client)
        other=db.execute("SELECT COALESCE(sum(s.investment_usdt),0) total FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id WHERE r.exchange_connection_id=%s AND r.status IN ('STARTING','RUNNING','STOPPING') AND s.status NOT IN ('STOPPED','STOPPED_BY_SL') AND NOT(s.run_id=%s AND s.symbol=%s)",(account['id'],symbol['run_id'],symbol['symbol'])).fetchone()['total']
        if available is not None:available=max(ZERO,available-other)
        if available is None or available<addition:raise ValueError('The LONG window is waiting for available funds after other strategies’ reserves.')
        fresh=client.position(symbol['symbol'])['list']
        if len(fresh)!=1 or identity(fresh[0])!=identity(position) or neutral_margin_collateral(client.exchange,fresh[0])!=neutral_margin_collateral(client.exchange,position):
            raise ValueError('The position changed before the budget window top-up.')
        facts=dict(source=POLICY,exchange=client.exchange,positionIdentity=identity(position),
            collateralBefore=str(neutral_margin_collateral(client.exchange,position)),positionBefore=position)
        rejected=db.execute("SELECT 1 FROM grid_auto_margin_transfers WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND status='REJECTED' AND facts=%s LIMIT 1",(*scope,Jsonb(facts))).fetchone()
        if rejected:raise ValueError('The window top-up was rejected; facts must be reconciled again.')
        row=db.execute("INSERT INTO grid_auto_margin_transfers(run_id,symbol,cycle_number,status,amount_usdt,facts) VALUES(%s,%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id",(*scope,addition,Jsonb(facts))).fetchone()
    if not row:return False
    try:client.add_margin(symbol['symbol'],str(addition))
    except Exception as exc:
        with worker.database.connect() as db:
            db.execute('UPDATE grid_auto_margin_transfers SET status=%s,error_text=%s WHERE id=%s',('REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN',str(exc),row['id']))
    else:
        with worker.database.connect() as db:db.execute("UPDATE grid_auto_margin_transfers SET status='ACCEPTED' WHERE id=%s",(row['id'],))
    return False


def protect_long(worker,client,symbol):
    if pending_long(worker.database,client,symbol):return 'UNCERTAIN'
    from .exchange.grid_margin import risk_facts
    from .exchange.fee_evidence import require_fee
    from .grid_balanced_budget import window as fit
    position=client.position(symbol['symbol'])['list'][0]
    if amount(position['size'])==0:return None
    if position.get('side')!='Buy' or str(position.get('positionIdx'))!='0' or amount(position['leverage'])!=amount(symbol['leverage']):
        raise ValueError('The LONG direction, position mode or leverage has changed.')
    fee=require_fee(client,symbol['symbol']);taker=max(amount(fee['takerFeeRate']),amount(symbol['taker_fee_rate']))
    instrument=client.instrument_info(symbol['symbol'])['list'][0]
    risk=risk_facts(client,symbol['symbol'],position,instrument,taker)
    result=fit(position,instrument,risk,[],taker,amount(symbol['investment_usdt']),allow_addition=True)
    if result['addition']>0:
        fund_long(worker,client,symbol,position,result['addition']);return 'UNCERTAIN'
    return None
