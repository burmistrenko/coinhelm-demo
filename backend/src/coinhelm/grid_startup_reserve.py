"""One durable startup allocation. Unknown margin writes are never replayed."""
from decimal import Decimal
from psycopg.types.json import Jsonb
from .trading_budget import amount
from .exchange.grid_margin import neutral_margin_collateral
from .multi_grid import _native_free_usdt


def identity(position):
    return {k:str(position.get(k)) for k in ('side','size','avgPrice','leverage','positionIdx')}


def ensure(worker,client,owner,proof,*,signed=False):
    if not proof or proof.get('policy')!='RESERVE_THEN_EQUAL_SIDES_V1':return True
    from .grid_progressive_reserve import POLICY as PROGRESSIVE
    if proof.get('allocationPolicy')==PROGRESSIVE:return True
    from .grid_reserve_first import startup_total
    reserve=startup_total(proof)  # + configured margin buffer
    if reserve==0:return True
    key=(f"signed:{owner['id']}" if signed else f"ordinary:{owner['run_id']}:{owner['symbol']}:{owner['cycle_number']}")
    with worker.database.connect() as db:
        attempt=db.execute('SELECT * FROM grid_startup_reserves WHERE scope_key=%s',(key,)).fetchone()
    if attempt and attempt['status']=='CONFIRMED':return True
    position=client.position(owner['symbol'])['list']
    if len(position)!=1 or amount(position[0]['size'])<=0:raise ValueError('The reserve is waiting for a confirmed position.')
    position=position[0]
    if str(position.get('positionIdx'))!='0' or position.get('side')!=('Sell' if signed else 'Buy'):
        raise ValueError('The direction of the position for the reserve has not been confirmed.')
    expected=amount(owner['plan']['entryQuantity'] if signed else owner['initial_market_quantity'])
    from .grid_position_build import gradual
    if gradual(owner['plan'] if signed else owner) and expected == 0:
        expected=amount(owner['plan']['quantity'] if signed else owner['quantity_per_cell'])
    if not attempt and amount(position['size'])!=expected:
        raise ValueError('The starting position has changed; reserve allocation is blocked.')
    collateral=neutral_margin_collateral(client.exchange,position)
    if attempt:
        # A lost response may be resolved only by the exact own cash delta and
        # unchanged inventory. Neither HTTP acceptance nor a missing row suffices.
        if (attempt['status'] in {'SUBMITTING','ACCEPTED','UNCERTAIN'}
                and identity(position)==attempt['facts']['positionBefore']
                and collateral-amount(attempt['facts']['collateralBefore'])==attempt['amount_usdt']):
            with worker.database.connect() as db:
                db.execute("UPDATE grid_startup_reserves SET status='CONFIRMED',updated_at=now() WHERE scope_key=%s",(key,))
            return True
        raise ValueError('The liquidation reserve is awaiting confirmation; top-up is blocked.')
    from .grid_operations import grid_operations
    with worker.database.connect() as db:
        if signed:
            account=db.execute('SELECT * FROM exchange_connections WHERE id=%s',(owner['exchange_connection_id'],)).fetchone()
        else:
            account=db.execute('SELECT a.*,r.trading_mode AS run_trading_mode FROM grid_runs r JOIN exchange_connections a ON a.id=r.exchange_connection_id WHERE r.id=%s',(owner['run_id'],)).fetchone()
        if not account:raise ValueError('The reserve account has not been verified.')
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(account['id']),))
        from .grid_neutral import require_entry
        require_entry(account)
        if grid_operations(worker.database,str(account['user_id']),str(account['id'])):
            raise ValueError('The reserve is waiting for the account operation to complete.')
        # Native free cash once; other strategies' reservations are subtracted
        # exactly once below (a bound worker wallet already carries them, and
        # _free_usdt would subtract them a second time).
        free=_native_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN')
        from .grid_neutral_portfolio import reserved
        other=reserved(worker.database,account['id'],exclude_run=owner['id'] if signed else None,client=client,
            # Demo LONGother LONG coins counted by the same shared function as before entry.
            ordinary=True,
            exclude_symbol=None if signed else (owner['run_id'],owner['symbol']))
        if not signed:
            rows=db.execute("""SELECT s.symbol,s.investment_usdt FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
                WHERE r.exchange_connection_id=%s AND r.status IN ('STARTING','RUNNING','STOPPING')
                AND s.status NOT IN ('STOPPED','STOPPED_BY_SL') AND NOT(s.run_id=%s AND s.symbol=%s)""",
                (account['id'],owner['run_id'],owner['symbol'])).fetchall()
            if True:  # Demo and Live
                # Same rule as Neutral — another
                # symbol reserves its budget minus what the exchange already holds for it.
                # The full budget stayed reserved after its entry had filled, so the 2nd..5th
                # coins of one LONG run never activated (free 2538 USDT, "not enough").
                pass  # counted above by the shared reserved(..., ordinary=True)
            else:
                other+=sum((amount(r['investment_usdt']) for r in rows),Decimal(0))
        if free is not None:free=max(Decimal(0),free-other)
        if free is None or free<reserve+amount(proof['openingCapitalUsdt']):
            raise ValueError('There are not enough available funds for the reserve and opening side.')
        fresh=client.position(owner['symbol'])['list']
        if len(fresh)!=1 or identity(fresh[0])!=identity(position) or neutral_margin_collateral(client.exchange,fresh[0])!=collateral:
            raise ValueError('The position changed before the reserve was allocated.')
        facts=dict(positionBefore=identity(position),collateralBefore=str(collateral),policy=proof['policy'])
        claimed=db.execute("""INSERT INTO grid_startup_reserves(scope_key,user_id,exchange_connection_id,symbol,status,amount_usdt,facts)
            VALUES(%s,%s,%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING scope_key""",
            (key,account['user_id'],account['id'],owner['symbol'],reserve,Jsonb(facts))).fetchone()
    if not claimed:return False
    try:client.add_margin(owner['symbol'],str(reserve))
    except Exception as exc:
        with worker.database.connect() as db:
            db.execute('UPDATE grid_startup_reserves SET status=%s,error_text=%s,updated_at=now() WHERE scope_key=%s',
                ('REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN',str(exc),key))
        return False
    with worker.database.connect() as db:
        db.execute("UPDATE grid_startup_reserves SET status='ACCEPTED',updated_at=now() WHERE scope_key=%s",(key,))
    if account.get('run_trading_mode') in ('DEMO','LIVE') or account.get('trading_mode') in ('DEMO','LIVE'):
        # confirm the exact cash delta right away instead of a pass later.
        import time
        for _ in range(4):
            time.sleep(0.5)
            from .exchange.binance_futures import fresh_reads
            with fresh_reads(client):
                fresh=client.position(owner['symbol'])['list']
            if (len(fresh)==1 and identity(fresh[0])==identity(position)
                    and neutral_margin_collateral(client.exchange,fresh[0])-collateral==reserve):
                with worker.database.connect() as db:
                    db.execute("UPDATE grid_startup_reserves SET status='CONFIRMED',updated_at=now() WHERE scope_key=%s",(key,))
                return True
    return False


def confirmed_amount(database,symbol):
    key=f"ordinary:{symbol['run_id']}:{symbol['symbol']}:{symbol['cycle_number']}"
    with database.connect() as db:
        row=db.execute('SELECT status,amount_usdt FROM grid_startup_reserves WHERE scope_key=%s',(key,)).fetchone()
    if not row:return Decimal(0)
    if row['status']!='CONFIRMED':raise ValueError('The allocation of the reserve has not yet been confirmed.')
    return amount(row['amount_usdt'])
