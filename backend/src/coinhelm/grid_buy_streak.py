"""User-configured consecutive full-cell BUY protection, shared native facts.

Caller holds the run lock. Rebuild from a complete explicit execution window;
never count local status transitions, repeated snapshots or the initial entry.
"""
from decimal import Decimal
from psycopg.types.json import Jsonb

ZERO=Decimal('0')


def projection(history, orders, exchange, start, end, *, opening_side='BUY'):
    if history.get('historyComplete') is not True:
        raise ValueError('The history of executions of the BUY protection is not yet complete.')
    owned={}
    for o in orders:
        if not o.get('exchange_order_id'):continue
        native=str(o['exchange_order_id'])
        if native in owned and str(owned[native]['id'])!=str(o['id']):
            raise ValueError('Cannot unambiguously attribute the Grid fill.')
        owned[native]=o
    totals={};last={};seen={};sales=[]
    for r in history.get('list',[]):
        o=owned.get(str(r.get('orderId','')))
        if not o:continue
        if exchange=='BINANCE':
            if r.get('positionSide')!='BOTH':raise ValueError('BUY execution mode is not confirmed.')
            identity=str(r['id']);ms=int(r['time']);qty=Decimal(str(r['qty']));side=r['side'].upper()
        elif exchange=='BYBIT':
            if r.get('execType')!='Trade':continue
            if str(r.get('positionIdx','0'))!='0':raise ValueError('BUY execution mode is not confirmed.')
            identity=str(r['execId']);ms=int(r['execTime']);qty=Decimal(str(r['execQty']));side=r['side'].upper()
        else:raise ValueError('The exchange does not support BUY protection.')
        if not identity or not qty.is_finite() or qty<=0 or not start<=ms<=end or side!=o['side'].upper():
            raise ValueError('Invalid BUY protection fill record.')
        fact=(str(r['orderId']),ms,str(qty),side)
        if identity in seen:
            if seen[identity]!=fact:raise ValueError('Conflicting BUY protection fills.')
            continue
        seen[identity]=fact
        key=str(o['id']);totals[key]=totals.get(key,ZERO)+qty;last[key]=max(ms,last.get(key,ms))
        if side!=opening_side:sales.append(ms)
    last_sale=max(sales,default=-1)
    buys=[]
    for o in orders:
        key=str(o['id']);filled=totals.get(key,ZERO)
        if filled>Decimal(str(o['quantity'])):raise ValueError('Executions exceed cell volume.')
        if o['role']!=f'CELL_{opening_side}' or o.get('extra_buy_batch_id'):continue
        if filled==Decimal(str(o['quantity'])) and filled>ZERO and last[key]>=last_sale:
            # Same-ms cross-side sequence is not known on both exchanges:
            # count the BUY conservatively rather than inventing sequence.
            buys.append(key)
    if opening_side == 'SELL':
        return dict(count=len(buys),lastBuyMs=last_sale,sellOrderIds=sorted(buys))
    return dict(count=len(buys),lastSaleMs=last_sale,buyOrderIds=sorted(buys))


def event(db,symbol,kind,proof):
    db.execute('INSERT INTO grid_buy_streak_events(run_id,symbol,cycle_generation,event_type,proof) VALUES(%s,%s,%s,%s,%s)',
               (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'],kind,Jsonb(proof)))


def supervise(worker,client,run,symbol):
    if symbol.get('status')!='RUNNING':return
    limit=symbol.get('buy_streak_limit');state=symbol.get('buy_streak_state') or {}
    if not limit and symbol.get('buy_pause_origin')!='STREAK':return
    now=client._clock_ms()
    if str(state.get('generation'))!=str(symbol['cycle_generation']):
        started=symbol.get('work_started_at')
        start=min(now,int(started.timestamp()*1000)) if started else now
        state=dict(generation=str(symbol['cycle_generation']),startMs=start,count=0,triggered=False)
    try:
        if limit:
            with worker.database.connect() as db:
                orders=db.execute("""SELECT * FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s
                    AND role IN ('CELL_BUY','CELL_SELL','FINAL_CLOSE')""",(symbol['run_id'],symbol['symbol'],symbol['cycle_number'])).fetchall()
            history=client.execution_history_window(symbol['symbol'],start_ms=state['startMs'],end_ms=now)
            result=projection(history,orders,getattr(client,'exchange',''),state['startMs'],now)
            state.update(result,error=None)
            if result['count']>=limit:
                state.update(triggered=True)
                if not symbol.get('buy_paused'):state['pauseMs']=now
            release=(not state.get('triggered') or result['lastSaleMs']>=state.get('pauseMs',now+1)) and result['count']<limit
        else:release=True
        if symbol.get('buy_pause_origin')=='STREAK' and release:
            # Finish cancellation/fill reconciliation before restoring remainders.
            worker._supervise_buy_pause(client,symbol)
            with worker.database.connect() as db:
                db.execute('UPDATE grid_run_symbols SET buy_streak_state=%s WHERE run_id=%s AND symbol=%s AND cycle_generation=%s',
                    (Jsonb(state),symbol['run_id'],symbol['symbol'],symbol['cycle_generation']))
                fresh=db.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s',
                    (symbol['run_id'],symbol['symbol'])).fetchone()
            if fresh['buy_pause_state']!='PAUSED':return
            worker._assert_new_live_exposure_enabled(symbol['run_id'])
            rows=client.position(symbol['symbol']).get('list') or []
            if not any(p.get('symbol')==symbol['symbol'] and p.get('side')=='Buy' and str(p.get('positionIdx'))=='0'
                       and Decimal(str(p.get('size') or 0))>0 for p in rows):
                raise ValueError('Resumption of BUY awaits confirmation of the open position.')
            state.update(triggered=False,pauseMs=None)
            with worker.database.connect() as db:
                blocked=db.execute("""SELECT id FROM grid_commands WHERE run_id=%s AND (symbol=%s OR symbol IS NULL)
                    AND command IN ('STOP_ALL','STOP_SYMBOL','CLOSE_POSITION','KEEP_POSITION','RESTART_SYMBOL','PAUSE_BUYS')
                    AND status IN ('PENDING','PROCESSING') LIMIT 1""",(symbol['run_id'],symbol['symbol'])).fetchone()
                if blocked:return
                changed=db.execute("""UPDATE grid_run_symbols SET buy_paused=false,buy_pause_state='ACTIVE',buy_pause_origin='NONE',
                    buy_pause_error=NULL,buy_policy_revision=buy_policy_revision+1,buy_streak_state=%s
                    WHERE run_id=%s AND symbol=%s AND status='RUNNING' AND cycle_generation=%s
                    AND buy_pause_origin='STREAK' AND buy_pause_state='PAUSED' RETURNING *""",
                    (Jsonb(state),symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchone()
                if changed:
                    db.execute("""UPDATE grid_orders SET status='WAITING_POST_ONLY',updated_at=now() WHERE run_id=%s AND symbol=%s
                        AND cycle_number=%s AND status='BUY_PAUSED'""",(symbol['run_id'],symbol['symbol'],symbol['cycle_number']))
                    event(db,symbol,'RESUME',state);symbol.update(changed)
            return
        need_pause=bool(limit and (state.get('triggered') or state.get('error')))
    except Exception as exc:
        state['error']=str(exc);need_pause=bool(limit)
    with worker.database.connect() as db:
        db.execute('UPDATE grid_run_symbols SET buy_streak_state=%s WHERE run_id=%s AND symbol=%s AND cycle_generation=%s',
            (Jsonb(state),symbol['run_id'],symbol['symbol'],symbol['cycle_generation']))
        if need_pause and not symbol.get('buy_paused'):
            manual=db.execute('''SELECT id FROM grid_commands WHERE run_id=%s AND symbol=%s AND command='PAUSE_BUYS'
                AND status IN ('PENDING','PROCESSING') AND policy_cycle_generation=%s AND policy_revision=%s LIMIT 1''',
                (symbol['run_id'],symbol['symbol'],symbol['cycle_generation'],symbol['buy_policy_revision'])).fetchone()
            changed=db.execute("""UPDATE grid_run_symbols SET buy_paused=true,buy_pause_origin='STREAK',buy_pause_state='PAUSING',
                buy_policy_revision=buy_policy_revision+%s,buy_pause_error=NULL WHERE run_id=%s AND symbol=%s
                AND status='RUNNING' AND cycle_generation=%s AND NOT buy_paused RETURNING *""",
                (0 if manual else 1,symbol['run_id'],symbol['symbol'],symbol['cycle_generation'])).fetchone()
            if changed:event(db,symbol,'PAUSE',state);symbol.update(changed)
    if symbol.get('buy_pause_origin')=='STREAK':worker._supervise_buy_pause(client,symbol)


_RUN_ACCOUNT=object()  # direct-helper default: the run's own account (the API always passes the selected one)


def _admit_demo(db,run,symbol,user_id,account_id):
    """Demo runs only: shared run -> coin row admission on THIS transaction, before any write.

    Live/legacy runs are untouched (no extra lock, no new refusal). Raises DemoSettingRefused (a ValueError)."""
    from .grid_demo_settings_admission import (
        DemoSettingRefused,OWNERSHIP_TEXT,admit_demo_buy_streak_setting,is_demo_run)
    if not is_demo_run(db,run['id']):return
    owner=run.get('user_id') if user_id is None else user_id
    if owner is None:raise DemoSettingRefused(OWNERSHIP_TEXT)
    if account_id is _RUN_ACCOUNT:
        own=db.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s',(str(run['id']),)).fetchone()
        account_id=own['exchange_connection_id'] if own else None
    admit_demo_buy_streak_setting(db,user_id=str(owner),account_id=str(account_id) if account_id else None,
                                  run_id=run['id'],symbol=symbol)


def save_policy(database,run,payload,*,user_id=None,account_id=_RUN_ACCOUNT):
    # the single write implementation lives in `save_policy_on` (same statements, same order),
    # run here on its own transaction exactly as before. Legacy/Live and direct callers are unchanged.
    with database.connect() as db:
        return save_policy_on(db,run,payload,user_id=user_id,account_id=account_id)


def save_policy_on(db,run,payload,*,user_id=None,account_id=_RUN_ACCOUNT,stale_error=ValueError):
    """The existing BUY-streak save on the CALLER's open transaction (no nested transaction).

    Unchanged order: lock_timeout 5s -> run advisory lock (same key as the worker) -> Demo admission
    -> coin row FOR UPDATE -> generation/revision check -> the same UPDATE -> one CONFIG event. Every refusal
    is raised BEFORE the first write. `stale_error` is the class of the existing stale refusal (default
    ValueError, unchanged for every legacy caller); the identified Demo save passes
    DemoSettingRefused (a ValueError subclass, same text) so its known refusal becomes a durable REFUSED proof."""
    db.execute("SET LOCAL lock_timeout='5s'")
    db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run['id']),))
    # Demo-only shared admission (run row -> coin row FOR UPDATE, stop flag/run status,
    # same-coin PENDING/PROCESSING command or run STOP_ALL) AFTER the existing advisory lock and BEFORE
    # the existing checks/writes below; a refusal writes nothing. Live/legacy: unchanged.
    _admit_demo(db,run,payload.symbol.strip().upper(),user_id,account_id)
    row=db.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s FOR UPDATE',
                   (run['id'],payload.symbol.strip().upper())).fetchone()
    if (not row or row['status']!='RUNNING' or str(row['cycle_generation'])!=str(payload.cycle_generation)
            or row['buy_streak_revision']!=payload.revision):
        raise stale_error('The BUY protection cycle or setting has changed. Update your card.')
    # Keep an active pause until supervision proves safe resumption.
    state=row.get('buy_streak_state') if row.get('buy_streak_limit') or row.get('buy_pause_origin')=='STREAK' else None
    if payload.limit and not state:
        now=db.execute('SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint AS ms').fetchone()['ms']
        state=dict(generation=str(row['cycle_generation']),startMs=now,count=0,triggered=False)
    db.execute('''UPDATE grid_run_symbols SET buy_streak_limit=%s,buy_streak_state=%s,
        buy_streak_revision=buy_streak_revision+1,updated_at=now() WHERE run_id=%s AND symbol=%s''',
        (payload.limit,Jsonb(state) if state else None,run['id'],row['symbol']))
    event(db,row,'CONFIG',dict(limit=payload.limit,revision=payload.revision+1))
    return dict(ok=True,buy_streak_limit=payload.limit,buy_streak_revision=payload.revision+1)


def finish_cycle(worker,symbol):
    """Called only after normal flat-cycle finalization/archive, never on flatness alone."""
    with worker.database.connect() as db:
        row=db.execute('SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s FOR UPDATE',
            (symbol['run_id'],symbol['symbol'])).fetchone()
        if (not row or row.get('buy_pause_origin')!='STREAK'
                or str(row['cycle_generation'])!=str(symbol['cycle_generation'])
                or row['status'] not in {'RUNNING','RESTARTING'}):return False
        manual=db.execute("""SELECT id FROM grid_commands WHERE run_id=%s AND (symbol=%s OR symbol IS NULL)
            AND command IN ('STOP_ALL','STOP_SYMBOL','CLOSE_POSITION','KEEP_POSITION','PAUSE_BUYS')
            AND status IN ('PENDING','PROCESSING') LIMIT 1""",(row['run_id'],row['symbol'])).fetchone()
        sale=db.execute("""SELECT id FROM grid_orders WHERE run_id=%s AND symbol=%s AND cycle_number=%s AND side='Sell'
            AND role IN ('CELL_SELL','FINAL_CLOSE') AND status IN ('FILLED','FILLED_PNL_PENDING','FILLED_NET_UNCONFIRMED')
            AND COALESCE(executed_quantity,quantity)>0 LIMIT 1""",(row['run_id'],row['symbol'],row['cycle_number'])).fetchone()
        if manual or not sale:return False
        db.execute("""UPDATE grid_run_symbols SET buy_paused=false,buy_pause_origin='NONE',buy_pause_state='ACTIVE',
            buy_pause_error=NULL,buy_streak_state=NULL,buy_policy_revision=buy_policy_revision+1
            WHERE run_id=%s AND symbol=%s""",(row['run_id'],row['symbol']))
        event(db,row,'CYCLE_RESET',dict(saleOrderId=str(sale['id']),cycle=row['cycle_number']))
        return True
