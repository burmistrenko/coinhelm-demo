"""Persistent account trade history; route reads never call an exchange."""
from datetime import datetime,timezone
from decimal import Decimal
import hashlib
import json
import logging
from psycopg.types.json import Jsonb
from .completed_economics import json_value,read_client

LOG=logging.getLogger(__name__)


def enqueue(database,account_id,symbol='*',watermark=0):
    if not symbol:return
    with database.connect() as db:
        db.execute('''INSERT INTO exchange_history_sync(exchange_connection_id,symbol,requested_ms)
            VALUES (%s,%s,%s) ON CONFLICT(exchange_connection_id,symbol) DO UPDATE
            SET requested_ms=greatest(exchange_history_sync.requested_ms,excluded.requested_ms),next_retry_at=now()
            WHERE excluded.requested_ms>exchange_history_sync.requested_ms''',(account_id,symbol,int(watermark)))


def long_close_ids(database,account,order_ids):
    with database.connect() as db:
        return {r['exchange_order_id'] for r in db.execute('''SELECT DISTINCT o.exchange_order_id FROM grid_orders o
            JOIN grid_runs r ON r.id=o.run_id WHERE r.exchange_connection_id=%s AND o.exchange_order_id=ANY(%s)
            AND o.role IN ('CELL_SELL','FINAL_CLOSE')''',(account['id'],order_ids)).fetchall()}


def save_receipts(database,account,history,client):
    from .dashboard import _build_closed_trades,_market_net
    from .grid_cell_reports import attach_cell_pairs
    raw=sorted(history.get('list',[]),key=lambda row:Decimal(str(row.get('updatedTime') or row.get('createdTime') or 0)),reverse=True)
    trades,_=_build_closed_trades({'list':raw})
    mark=None
    if account['exchange']=='BINANCE':
        if any((row.get('feeByAsset') or {}).get('BNB') for row in raw):
            from .exchange.bybit import BybitError
            try:mark=client.mark_price('BNBUSDT')
            except BybitError:pass
        for trade,fact in zip(trades,raw):
            trade['netPnlMarketUsdt'],trade['feeMarketUsdt']=_market_net(fact,Decimal(str(mark['price'])) if mark else None)
            if mark:trade['feeValuation']={'basis':'BNB_MARK_AT_RECONCILIATION',**mark}
    from .grid_cycle_economics import READ_ERRORS
    enrich=[];unpaired=[]
    for trade,fact in zip(trades,raw):
        if not trade.get('symbol') or not trade.get('orderId'):continue
        closed_ms=int(trade.get('closedAt') or 0)
        if closed_ms<=0:continue
        cash={key:fact.get(key) for key in ('orderId','symbol','updatedTime','createdTime','qty','closedSize','closedPnl','grossPnlUsdt','feeByAsset','openFee','closeFee')}
        digest=hashlib.sha256(json.dumps(json_value(cash),sort_keys=True).encode()).hexdigest()
        trade['archiveVerifiedAt']=datetime.now(timezone.utc).isoformat()
        with database.connect() as db:
            old=db.execute('''SELECT cash_hash,payload FROM exchange_closed_trade_archive
                WHERE exchange_connection_id=%s AND symbol=%s AND order_id=%s''',(account['id'],trade['symbol'],str(trade['orderId']))).fetchone()
            if old and old['cash_hash']==digest:
                if old['payload'].get('netPnlMarketUsdt') is None and trade.get('netPnlMarketUsdt') is not None:
                    extra={key:trade[key] for key in ('netPnlMarketUsdt','feeMarketUsdt','feeValuation') if trade.get(key) is not None}
                    db.execute('''UPDATE exchange_closed_trade_archive SET payload=payload || %s WHERE exchange_connection_id=%s AND symbol=%s AND order_id=%s''',
                               (Jsonb(json_value(extra)),account['id'],trade['symbol'],str(trade['orderId'])))
                # Never revalue historical NET when only the current BNB price
                # changed. An exact pair proof can still fill a formerly missing detail.
                if (old['payload'].get('gridPair') or {}).get('status')!='COMPLETE' and (trade.get('gridPair') or {}).get('status')=='COMPLETE':
                    db.execute('''UPDATE exchange_closed_trade_archive SET payload=payload || %s
                        WHERE exchange_connection_id=%s AND symbol=%s AND order_id=%s''',
                        (Jsonb({'gridPair':json_value(trade['gridPair'])}),account['id'],trade['symbol'],str(trade['orderId'])))
                # LONG closes saved before their pair reports existed get the report once; any answer
                # (even UNKNOWN with its reason) is stored, so they are not read again on every sync.
                if not old['payload'].get('gridPair'):unpaired.append(trade)
                continue
            enrich.append(trade)
            db.execute('''INSERT INTO exchange_closed_trade_archive
                (exchange_connection_id,symbol,order_id,closed_at_ms,cash_hash,raw_receipt,payload)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(exchange_connection_id,symbol,order_id) DO UPDATE SET
                closed_at_ms=excluded.closed_at_ms,cash_hash=excluded.cash_hash,raw_receipt=excluded.raw_receipt,
                payload=excluded.payload,verified_at=now()
                WHERE excluded.closed_at_ms>=exchange_closed_trade_archive.closed_at_ms''',
                (account['id'],trade['symbol'],str(trade['orderId']),closed_ms,digest,Jsonb(json_value(fact)),Jsonb(json_value(trade))))
    if unpaired:
        # 'initiator' is computed on read and is not archived, so LONG closes saved before their pair
        # reports existed are found by their order in grid_orders; any answer (even UNKNOWN) is stored.
        own=long_close_ids(database,account,[str(t['orderId']) for t in unpaired])
        enrich.extend(t for t in unpaired if str(t['orderId']) in own)
    # Commit base native receipts before slower optional pair accounting.
    # Pages can display saved trades while this independent work continues.
    if enrich and account.get('trading_mode')=='DEMO':
        # on archived closes keep the account's last exchange-confirmed Demo fees.
        from .exchange.fee_evidence import remember_confirmed
        try:remember_confirmed(database,account,client,[t['symbol'] for t in enrich])
        except Exception:LOG.warning('demo_fee_confirmed_pending account=%s',account.get('id'))
    if enrich:
        try:attach_cell_pairs(database,account,enrich,client)
        except READ_ERRORS:pass
        for trade in enrich:
            if not trade.get('gridPair'):continue
            with database.connect() as db:
                db.execute('''UPDATE exchange_closed_trade_archive SET payload=payload || %s
                    WHERE exchange_connection_id=%s AND symbol=%s AND order_id=%s''',
                    (Jsonb({'gridPair':json_value(trade['gridPair'])}),account['id'],trade['symbol'],str(trade['orderId'])))
    return trades


def read(database,account,*,day_start_ms=None,history_from_ms=None,history_to_ms=None,history_symbols=None,history_order_ids=None):
    from .dashboard import _closed_pnl_summary
    identity=str(account['id']);enqueue(database,identity)
    with database.connect() as db:
        all_rows=[row['payload'] for row in db.execute('''SELECT payload FROM exchange_closed_trade_archive
            WHERE exchange_connection_id=%s ORDER BY closed_at_ms DESC,symbol,order_id''',(identity,)).fetchall()]
        state=db.execute("SELECT * FROM exchange_history_sync WHERE exchange_connection_id=%s AND symbol='*'",(identity,)).fetchone()
    selected=[row for row in all_rows if (history_from_ms is None or int(row['closedAt'])>=history_from_ms)
              and (history_to_ms is None or int(row['closedAt'])<history_to_ms)
              and (history_symbols is None or row['symbol'] in history_symbols)
              and (history_order_ids is None or str(row['orderId']) in set(map(str,history_order_ids.get(row['symbol'],[]))))]
    initialized=bool(state and state['initialized'])
    status='READY' if initialized else 'LOADING'
    net,gross,fees=_closed_pnl_summary(selected)
    result={'closedTrades':selected,'historyStatus':status,'historyScope':'PERSISTED_ACCOUNT_CLOSED_TRADES',
        'asOf':state['synced_at'].isoformat() if state and state['synced_at'] else None,
        'historyWarning':None,'closedTradesPnlUsdt':net,'closedTradesGrossPnlUsdt':gross,'closedTradesFeeByAsset':fees,
        'marketNetBasis':'BNB_MARK_AT_RECONCILIATION', 'historySelection':'RANGE' if history_from_ms is not None else 'ALL'}
    if state and state['last_error']:
        result['historyWarning']='Saved history is available; background reconciliation is temporarily waiting for the exchange.'
    if day_start_ms is not None:
        today=[row for row in all_rows if int(row['closedAt'])>=day_start_ms]
        result['todayPnlStatus']=status
        result['todayPnlUsdt']=_closed_pnl_summary(today)[0] if initialized else None
        result['todayNetPnlMarketUsdt']=str(sum((Decimal(str(row['netPnlMarketUsdt'])) for row in today),Decimal(0))) if initialized and all(row.get('netPnlMarketUsdt') is not None for row in today) else None
        result['todayNetPnlMarketStatus']=status
    return result


def seed_journal_events(database):
    # A private-stream gap is recovered from durable local fill/terminal facts.
    with database.connect() as db:
        rows=db.execute('''SELECT exchange_connection_id,symbol,max(ms) AS ms FROM (
          SELECT exchange_connection_id,symbol,execution_time_ms AS ms FROM binance_executions
          UNION ALL SELECT n.exchange_connection_id,n.symbol,floor(extract(epoch FROM o.updated_at)*1000)::bigint
            FROM neutral_grid_orders o JOIN neutral_grid_runs n ON n.id=o.run_id WHERE o.status='FILLED'
          UNION ALL SELECT g.exchange_connection_id,o.symbol,floor(extract(epoch FROM o.updated_at)*1000)::bigint
            FROM grid_orders o JOIN grid_runs g ON g.id=o.run_id WHERE o.status LIKE 'FILLED%%'
          UNION ALL SELECT exchange_connection_id,symbol,floor(extract(epoch FROM completed_at)*1000)::bigint
            FROM calculator_orders WHERE completed_at IS NOT NULL
          -- a native liquidation/external close of a SHORT/Neutral grid is not a
          -- grid fill; without this its closed trade never reached the reports (Bybit AVAX/DOGE).
          UNION ALL SELECT exchange_connection_id,symbol,(protection_trigger->>'closedAtMs')::bigint
            FROM neutral_grid_runs WHERE protection_trigger ? 'closedAtMs'
              AND protection_trigger->>'closedAtMs' ~ '^[0-9]+$'
        ) facts WHERE exchange_connection_id IS NOT NULL GROUP BY exchange_connection_id,symbol''').fetchall()
    for row in rows:enqueue(database,str(row['exchange_connection_id']),row['symbol'],row['ms'])


def process_once(worker):
    started_ms=int(datetime.now(timezone.utc).timestamp()*1000)
    seed_journal_events(worker.database)
    with worker.database.connect() as db:
        job=db.execute('''SELECT q.*,a.user_id,a.exchange,a.trading_mode,a.title,a.id FROM exchange_history_sync q
            JOIN exchange_connections a ON a.id=q.exchange_connection_id
            WHERE q.requested_ms>q.verified_ms AND q.next_retry_at<=now()
              AND a.verification_status IS DISTINCT FROM 'key_expired' AND a.verification_status IS DISTINCT FROM 'reconnect_required'
            ORDER BY a.trading_mode='LIVE' DESC,q.symbol='*' DESC,q.next_retry_at LIMIT 1''').fetchone()
    if not job:return False
    with worker.database.connect() as lock:
        scope='closed-trade-archive:'+str(job['id'])+':'+job['symbol']
        if not lock.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked',(scope,)).fetchone()['locked']:return False
        try:
            with read_client(worker,job) as client:
                if job['symbol']=='*':
                    # Persist each completed symbol/page as it arrives. A failed
                    # final page never clears previously received trade facts.
                    callback=lambda rows:save_receipts(worker.database,job,{'list':rows},client)
                    if job['exchange']=='BINANCE':history=client.closed_pnl(on_partial=callback)
                    else:history=client.closed_pnl_history(on_partial=callback)
                else:history=client.closed_pnl_for_symbol(job['symbol'])
                save_receipts(worker.database,job,history,client)
            with worker.database.connect() as db:
                db.execute('''UPDATE exchange_history_sync SET verified_ms=%s,initialized=true,synced_at=now(),last_error=NULL
                    WHERE exchange_connection_id=%s AND symbol=%s''',(job['requested_ms'],job['id'],job['symbol']))
                if job['symbol']=='*':
                    # Full retained-account reconciliation already covered the
                    # symbol jobs that existed before it started. A newer fill
                    # remains pending; do not download the same archive twice.
                    db.execute('''UPDATE exchange_history_sync SET verified_ms=requested_ms,
                        initialized=true,synced_at=now(),last_error=NULL
                        WHERE exchange_connection_id=%s AND symbol<>'*' AND requested_ms<=%s''',
                        (job['id'],started_ms))
        except Exception as exc:
            with worker.database.connect() as db:
                # an expired key (Bybit 33004) cannot succeed by retrying every 30 s;
                # it filled the shared request budget (121 refused reads in 5 min). Retry in 6 h.
                expired='(33004)' in str(exc)
                db.execute('''UPDATE exchange_history_sync SET last_error=%s,next_retry_at=now()+(%s * interval '1 second')
                    WHERE exchange_connection_id=%s AND symbol=%s''',(str(exc)[:1000],21600 if expired else 30,job['id'],job['symbol']))
            LOG.warning('closed_trade_archive_pending account=%s symbol=%s',job['id'],job['symbol'])
    return True


def run_forever(worker,poll_seconds):
    while not worker._shutdown_event.is_set():
        try:process_once(worker)
        except Exception:LOG.exception('closed_trade_archive_background_failed')
        worker._shutdown_event.wait(poll_seconds)
