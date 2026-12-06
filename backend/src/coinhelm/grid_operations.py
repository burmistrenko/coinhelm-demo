"""Durable account-level admission lock, without calls to an exchange."""
from contextlib import nullcontext

from fastapi import HTTPException


def grid_operations(database, user_id, account_id=None, *, connection=None):
    # an optional caller connection evaluates the SAME guard inside the caller's admission
    # transaction (default None = own connection, unchanged behaviour for every existing caller).
    with (nullcontext(connection) if connection is not None else database.connect()) as db:
        rows = db.execute("""
          WITH operations AS (
            SELECT s.run_id,s.symbol,'NATIVE_TP' AS kind,'UNCERTAIN' AS phase
            FROM grid_run_symbols s WHERE s.retained_native_tp_enabled
              AND s.status='POSITION_ONLY' AND s.native_tp_state->>'status' IN ('VERIFYING','CANCELLING')
            UNION ALL
            SELECT run_id,symbol,'RESTORE' AS kind,status AS phase
            FROM grid_restorations WHERE status IN
              ('CANCELLING','MARGIN_SUBMITTING','MARGIN_ACCEPTED','RESTORING','UNCERTAIN')
            UNION ALL
            SELECT run_id,symbol,'ORDER_CANCEL' AS kind,CASE WHEN proof->>'routePhase' IN ('PLANNED','SENT') THEN 'REDIRECT' ELSE 'UNCERTAIN' END AS phase
            FROM grid_order_cancellations WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')
            UNION ALL
            SELECT run_id,symbol,'ORDER_PRICE' AS kind,'UNCERTAIN' AS phase
            FROM grid_order_price_edits WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')
            UNION ALL
            SELECT run_id,symbol,'MARGIN_RETURN' AS kind,
              CASE WHEN status IN ('SUBMITTING','UNCERTAIN') THEN 'UNCERTAIN' ELSE status END AS phase
            FROM grid_margin_returns WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')
            UNION ALL
            SELECT run_id,symbol,'EXTRA_BUY' AS kind,status AS phase
            FROM grid_extra_buy_batches WHERE status NOT IN ('QUOTED','DONE','ABORTED')
            UNION ALL
            SELECT run_id,symbol,'LIFEBUOY','UNCERTAIN' FROM grid_lifebuoys
              WHERE status='SELL_SUBMITTING'
            UNION ALL
            SELECT run_id,symbol,'MARGIN' AS kind,
              CASE WHEN margin_transfer_state IN ('SUBMITTING','UNCERTAIN') THEN 'UNCERTAIN'
                   ELSE 'PENDING' END AS phase
            FROM grid_commands WHERE command='ADD_MARGIN' AND
              (status IN ('PENDING','PROCESSING') OR margin_transfer_state IN ('SUBMITTING','UNCERTAIN'))
            UNION ALL
            SELECT run_id,symbol,'MARGIN',status FROM grid_auto_margin_transfers
              WHERE status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')
            UNION ALL
            SELECT run_id,symbol,'MARGIN',status FROM grid_budget_margin_allocations
              WHERE status IN ('SUBMITTING','UNCERTAIN')
            UNION ALL
            SELECT run_id,symbol,'MARGIN',status FROM grid_budget_margin_rebalances
              WHERE status IN ('SUBMITTING','UNCERTAIN')
            UNION ALL
            SELECT run_id,symbol,'SELL_RESEED',
              CASE WHEN status IN ('RETURN_SUBMITTING','BUY_SUBMITTING') THEN 'UNCERTAIN' ELSE status END
              FROM grid_sell_reseeds
              WHERE status NOT IN ('DONE','CANCELLED','ABORTED')
            UNION ALL
            SELECT run_id,symbol,'DOWNSIDE_CLOSE','CLOSING' FROM grid_run_symbols
              WHERE status IN ('STOPPING','RESTARTING') AND close_method='GRID_DOWNSIDE_PROTECTION'
          ), neutral_operations AS (
            SELECT n.id AS neutral_run_id,n.symbol,'NATIVE_TP' AS kind,'UNCERTAIN' AS phase
            FROM neutral_grid_runs n JOIN neutral_grid_orders o ON o.run_id=n.id
            WHERE o.kind='TP' AND o.status IN ('SENT','UNCERTAIN')
            UNION ALL
            SELECT neutral_grid_tp_edits.run_id AS neutral_run_id,neutral_grid_runs.symbol,'NATIVE_TP' AS kind,neutral_grid_tp_edits.status AS phase FROM neutral_grid_tp_edits
              JOIN neutral_grid_runs ON neutral_grid_runs.id=neutral_grid_tp_edits.run_id
              WHERE neutral_grid_tp_edits.status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')
            UNION ALL
            SELECT neutral_run_id,symbol,'MARGIN' AS kind,status AS phase FROM grid_auto_margin_transfers
            WHERE neutral_run_id IS NOT NULL AND status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')
            UNION ALL
            SELECT neutral_run_id,symbol,'MARGIN_RETURN',status FROM grid_margin_returns
            WHERE neutral_run_id IS NOT NULL AND status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')
            UNION ALL
            SELECT id,symbol,'UPSIDE_CLOSE','CLOSING' FROM neutral_grid_runs
            WHERE status='STOPPING' AND protection_trigger->>'reason'='GRID_UPSIDE_PROTECTION'
            UNION ALL
            SELECT r.id,r.symbol,'ORDER_PRICE','UNCERTAIN' FROM neutral_grid_runs r
              JOIN neutral_grid_orders o ON o.run_id=r.id WHERE o.pending_price IS NOT NULL AND r.status<>'STOPPED'
          )
          SELECT DISTINCT r.exchange_connection_id AS account_id,a.title AS account_title,
            a.exchange,a.trading_mode,o.symbol,o.kind,o.phase
          FROM operations o JOIN grid_runs r ON r.id=o.run_id
          JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=r.user_id
          WHERE r.user_id=%s AND (%s::uuid IS NULL OR r.exchange_connection_id=%s::uuid)
          UNION
          SELECT r.exchange_connection_id,a.title,a.exchange,a.trading_mode,o.symbol,o.kind,o.phase
          FROM neutral_operations o
          JOIN neutral_grid_runs r ON r.id=o.neutral_run_id
          JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=r.user_id
          WHERE r.user_id=%s AND (%s::uuid IS NULL OR r.exchange_connection_id=%s::uuid)
          ORDER BY account_id,symbol,kind,phase
        """, (user_id,account_id,account_id,user_id,account_id,account_id)).fetchall()
        partials = db.execute("""SELECT p.symbol,p.status,a.id AS account_id,a.title AS account_title,
            a.exchange,a.trading_mode FROM position_partial_closes p JOIN exchange_connections a
            ON a.id=p.exchange_connection_id WHERE p.user_id=%s AND (%s::uuid IS NULL OR a.id=%s::uuid)
            AND p.status IN ('PREPARING','SUBMITTING','UNCERTAIN','OPEN','CANCELLING')""",
            (user_id,account_id,account_id)).fetchall()
        startup=db.execute("""SELECT x.symbol,x.status,a.id AS account_id,a.title AS account_title,a.exchange,a.trading_mode
            FROM grid_startup_reserves x JOIN exchange_connections a ON a.id=x.exchange_connection_id
            WHERE x.user_id=%s AND (%s::uuid IS NULL OR a.id=%s::uuid)
            AND x.status IN ('SUBMITTING','ACCEPTED','UNCERTAIN')""",(user_id,account_id,account_id)).fetchall()
    return [dict(accountId=str(r['account_id']), accountTitle=r['account_title'],
                 exchange=r['exchange'],tradingMode=r['trading_mode'],symbol=r['symbol'],
                 kind=r['kind'],uncertain=r['phase'] in {'UNCERTAIN','SUBMITTING','MARGIN_SUBMITTING'},
                 message=operation_message(r['kind'],r['phase'])) for r in rows] + [
        dict(accountId=str(r['account_id']),accountTitle=r['account_title'],exchange=r['exchange'],
             tradingMode=r['trading_mode'],symbol=r['symbol'],kind='PARTIAL_CLOSE',
             uncertain=r['status'] in {'SUBMITTING','UNCERTAIN','CANCELLING'},
             message='Partial close is active. Manage its fills or cancel its unfilled remainder through “Close part”.') for r in partials] + [dict(accountId=str(r['account_id']),accountTitle=r['account_title'],exchange=r['exchange'],
             tradingMode=r['trading_mode'],symbol=r['symbol'],kind='MARGIN',uncertain=r['status']!='ACCEPTED',
             message='Confirming allocation of the liquidation reserve. Another top-up is blocked.') for r in startup]


def operation_message(kind, phase):
    if kind == 'NATIVE_TP':
        return 'Reconciling the submitted exchange TP. Duplicate placement and competing changes are blocked until confirmation.'
    if kind == 'RESTORE':
        return 'Grid recovery: checking pair cancellations, margins and orders. The history of the original cycle is preserved; resending is blocked.'
    if kind == 'ORDER_CANCEL' and phase == 'REDIRECT':
        return 'Cancellation confirmed. Processing the chosen handling of the SELL remainder. Awaiting exact exchange confirmation; another sale is blocked.'
    if kind == 'ORDER_CANCEL':
        return 'Canceling the selected order and awaiting exchange confirmation. Resubmission is blocked.'
    if kind == 'ORDER_PRICE':
        return 'Amending the cell price and reconciling the exact exchange order. Resubmission is blocked.'
    if kind == 'LIFEBUOY':
        return 'Lifebuoy: we check the sent SELL. Repeated orders are blocked until the exchange confirms them.'
    if kind == 'MARGIN_RETURN':
        return 'The margin return is awaiting exchange confirmation. Resubmission is blocked.'
    if kind == 'EXTRA_BUY':
        return 'Extra BUY: checking margin and orders with Binance. Re-addition is blocked until confirmation.'
    if kind == 'SELL_RESEED':
        return 'Restoring an ordinary SELL cell. Reconciling the returned budget and additional buy. Further actions are blocked until the exchange confirms the result.'
    if kind == 'DOWNSIDE_CLOSE':
        return 'Protection below the BUY grid closes the grid. We are awaiting confirmation of complete closure.'
    if kind == 'UPSIDE_CLOSE':
        return 'Protection above the SELL grid closes the SHORT Grid. We are awaiting confirmation of complete closure.'
    if phase in {'UNCERTAIN','SUBMITTING'}:
        return 'Margin top-up submitted; its outcome is not yet confirmed. Exchange reconciliation is required and resubmission is blocked.'
    return 'Margin is being added. Awaiting operation completion and exchange confirmation.'


def require_grid_idle(database, user_id, account_id=None, *, connection=None):
    operations = grid_operations(database,user_id,account_id,connection=connection)
    if operations:
        first=operations[0]
        raise HTTPException(status_code=409,detail=f"{first['symbol']}: {first['message']} Grid management is temporarily disabled.")
