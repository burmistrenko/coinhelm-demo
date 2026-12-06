"""Account-scoped HTTP orchestration, shared exchange workflow lives elsewhere."""
from uuid import UUID
from .grid_worker import GridWorker
from .grid_margin_return import quote, apply, reconcile, demo_manual_return
from .grid_operations import require_grid_idle


MISSING_RUN='There is no active or retained position in the current session.'


def verified_return_context(c,user_id,run,s,*,neutral):
    """Demo manual-return marker from the database account/run rows only (never payload/JSON/URL).

    The stated mode comes from rows the caller ALREADY loaded: the owned ordinary run
    (run.trading_mode) or the Neutral row joined to its account (s.trading_mode). Anything other
    than exactly 'DEMO' (Live, missing/unmarked legacy callers) returns None with NO new query,
    so Live keeps the exact legacy path. Only an anticipated Demo is re-verified in the database:
    ordinary requires the owned run AND its account to be DEMO; Neutral (no run mode column)
    requires the owned neutral run joined to a DEMO account. A disagreeing or absent row refuses.
    """
    stated=(s or {}).get('trading_mode') if neutral else (run or {}).get('trading_mode')
    if stated!='DEMO':
        return None
    if neutral:
        account=c.execute("""SELECT a.id,a.exchange,a.trading_mode,a.trading_mode AS run_mode
          FROM neutral_grid_runs r JOIN exchange_connections a ON a.id=r.exchange_connection_id
          WHERE r.id=%s AND r.user_id=%s AND r.exchange_connection_id=%s""",
          (run['id'],user_id,run['exchange_connection_id'])).fetchone()
    else:
        account=c.execute("""SELECT a.id,a.exchange,a.trading_mode,r.trading_mode AS run_mode
          FROM grid_runs r JOIN exchange_connections a ON a.id=r.exchange_connection_id
          WHERE r.id=%s AND r.user_id=%s AND r.exchange_connection_id=%s""",
          (run['id'],user_id,run['exchange_connection_id'])).fetchone()
    if not account or account['trading_mode']!='DEMO' or account['run_mode']!='DEMO':
        raise ValueError(MISSING_RUN)  # anticipated Demo contradicted by the database: refuse
    return demo_manual_return(dict(id=account['id'],exchange=account['exchange'],trading_mode='DEMO'))


def handle(request,user_id,payload,action,run,*,neutral=False):
    worker=GridWorker(request.app.state.config)
    db=worker.database
    symbol=str(payload.get('symbol','')).strip().upper()
    owner_column='neutral_run_id' if neutral else 'run_id'
    with db.connect() as guard:
        guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(run['id']),))
        if not guard.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok',('extra-buy:'+str(run['exchange_connection_id']),)).fetchone()['ok']:
            raise ValueError('Another transaction is being processed on the account.')
        if neutral and not guard.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok',
                                         (str(run['exchange_connection_id']),)).fetchone()['ok']:
            raise ValueError('Another transaction is being processed on the account.')
        with db.connect() as c:
            if neutral:
                s=c.execute("""SELECT n.id AS neutral_run_id,n.symbol,n.status,n.exchange_connection_id,n.plan->>'takerFeeRate' AS taker_fee_rate,
                                  a.trading_mode,a.live_trading_enabled,a.verification_status
                  FROM neutral_grid_runs n JOIN exchange_connections a ON a.id=n.exchange_connection_id
                  WHERE n.id=%s AND n.symbol=%s AND n.user_id=%s AND n.exchange_connection_id=%s""",
                  (run['id'],symbol,user_id,run['exchange_connection_id'])).fetchone()
            else:
                s=c.execute("""SELECT s.* FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
                  WHERE s.run_id=%s AND s.symbol=%s AND r.user_id=%s AND r.status='RUNNING'
                  AND s.status IN ('RUNNING','POSITION_ONLY')""",(run['id'],symbol,user_id)).fetchone()
            if not s:raise ValueError('There is no active or retained position in the current session.')
            manual=verified_return_context(c,user_id,run,s,neutral=neutral) if action in ('quote','apply') else None
            row=None
            if payload.get('returnId'):
                identity=str(UUID(str(payload['returnId'])))
                row=c.execute(f'SELECT * FROM grid_margin_returns WHERE id=%s AND {owner_column}=%s AND symbol=%s',(identity,run['id'],symbol)).fetchone()
                if not row:raise ValueError('No margin return calculation was found on this account.')
            elif action=='status':
                row=c.execute(f'SELECT * FROM grid_margin_returns WHERE {owner_column}=%s AND symbol=%s ORDER BY created_at DESC LIMIT 1',(run['id'],symbol)).fetchone()
        with worker._client(user_id,connection_id=str(run['exchange_connection_id'])) as client:
            if neutral:client.assert_neutral_environment(s['trading_mode'])
            if action=='status':return reconcile(db,client,s,row) if row else None
            if action=='apply' and row and row['status']!='QUOTED':return reconcile(db,client,s,row)
            if neutral and s['status']!='POSITION_ONLY' and not (action=='quote' and s['status']=='RUNNING'):
                raise ValueError('To return the neutral grid margin, first leave only the position.')
            require_grid_idle(db,user_id,str(run['exchange_connection_id']))
            if action=='quote':return quote(db,client,s,target_pct=payload.get('targetPct','3'),manual=manual)
            if action=='apply' and row:
                if neutral:
                    from .grid_neutral import require_entry
                    require_entry(s)
                else:
                    worker._assert_new_live_exposure_enabled(run['id'])
                return apply(db,client,s,row,manual=manual)
    raise ValueError('Unknown margin return action.')
