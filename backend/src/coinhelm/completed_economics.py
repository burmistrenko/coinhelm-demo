"""Durable completed results. Page reads use PostgreSQL only.

The background reconciler reuses existing exchange-specific economics. Ready
snapshots have no TTL; errors cannot erase them. A changed own close journal
requires a new proof. No trade or mutable admission facts are cached here.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import logging
from dataclasses import dataclass
from psycopg.types.json import Jsonb

LOG=logging.getLogger(__name__)
ECONOMIC_KEYS=frozenset('gross_pnl_usdt fee_by_asset fee_marks funding_usdt full_cycle_net_usdt net_pnl_market_usdt net_pnl_usdt market_pnl_status market_net_basis pnl_breakdown_status pnl_breakdown_basis final_close_gross_usdt final_close_fee_by_asset final_close_net_market_usdt lifebuoy_result history_warning bnb_mark_price bnb_mark_time exchange_trades lot_accounting'.split())
CALCULATOR_KEYS=frozenset('closedAt closedQuantity entryPrice exitPrice net gross fees partialClose closeFacts message'.split())


def json_value(value):
    return json.loads(json.dumps(value,default=str,sort_keys=True))


def source_hash(base,orders=()):
    # Display/valuation fields and worker updated_at are deliberately excluded.
    keys=('run_id','id','symbol','cycle_number','short_cycle_number','status','final_close_order_id','closing_order_ids','filled_quantity','final_close_quantity','stopped_at','completed_at')
    facts={key:base.get(key) for key in keys if key in base}
    if 'closing_order_ids' in facts:facts['closing_order_ids']=sorted(map(str,facts['closing_order_ids'] or []))
    facts['orders']=sorted([dict(id=str(o['id']),native=str(o.get('exchange_order_id') or ''),status=o['status'],side=o['side'],quantity=str(o['quantity']),executed=str(o.get('executed_quantity') or 0)) for o in orders],key=lambda x:x['id'])
    return hashlib.sha256(json.dumps(json_value(facts),sort_keys=True).encode()).hexdigest()


@dataclass
class Source:
    kind:str
    base:dict
    raw:dict
    orders:list
    @property
    def key(self):
        return (self.kind,str(self.base.get('run_id') or self.base['id']),self.base['symbol'],int(self.base.get('cycle_number',0)))
    @property
    def fingerprint(self):return source_hash(self.raw,self.orders)
    @property
    def completed_at(self):return self.raw.get('stopped_at') or self.raw.get('completed_at')


def collect(database,account):
    from .repositories import GridRepository,CalculatorOrderRepository
    from .grid_neutral_history import completed_neutral_runs,completed_neutral_row
    from .calculator_history import calculator_history_items
    user,identity=str(account['user_id']),str(account['id'])
    sources=[]
    for row in GridRepository(database).history(user,identity):
        base={**row,'history_warning':'Awaiting background reconciliation of the completed cycle.'}
        sources.append(Source('LONG',base,row,[]))
    for run,orders in completed_neutral_runs(database,user,identity):
        sources.append(Source('SIGNED',completed_neutral_row(account,run,orders),run,orders))
    rows=CalculatorOrderRepository(database).completed_for_account(user,identity)
    for raw,base in zip(rows,calculator_history_items(rows,[],account['exchange'])):
        sources.append(Source('CALCULATOR',base,raw,[]))
    return sources


class CompletedStore:
    def __init__(self,database):self.database=database
    def ensure(self,account_id,source):
        with self.database.connect() as db:
            db.execute('''INSERT INTO completed_economic_snapshots
                (exchange_connection_id,kind,entity_id,symbol,cycle_number,source_hash,completed_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(exchange_connection_id,kind,entity_id,symbol,cycle_number)
                DO UPDATE SET prior_versions=CASE WHEN completed_economic_snapshots.verified_source_hash IS NULL THEN completed_economic_snapshots.prior_versions ELSE completed_economic_snapshots.prior_versions || jsonb_build_array(jsonb_build_object('sourceHash',completed_economic_snapshots.verified_source_hash,'payload',completed_economic_snapshots.payload,'verifiedAt',completed_economic_snapshots.verified_at)) END,
                source_hash=excluded.source_hash,ready=false,next_retry_at=now(),last_error=NULL
                WHERE completed_economic_snapshots.source_hash<>excluded.source_hash''',
                (account_id,*source.key,source.fingerprint,source.completed_at))
    def get(self,account_id,source):
        with self.database.connect() as db:
            return db.execute('''SELECT * FROM completed_economic_snapshots WHERE
                exchange_connection_id=%s AND kind=%s AND entity_id=%s AND symbol=%s AND cycle_number=%s''',(account_id,*source.key)).fetchone()
    def prepare(self,account_id,sources):
        with self.database.connect() as db:
            saved=db.execute('SELECT * FROM completed_economic_snapshots WHERE exchange_connection_id=%s',(account_id,)).fetchall()
        values={(row['kind'],str(row['entity_id']),row['symbol'],row['cycle_number']):row for row in saved}
        for source in sources:
            previous=values.get(source.key)
            if previous is None or previous['source_hash']!=source.fingerprint:
                self.ensure(account_id,source);values[source.key]=self.get(account_id,source)
        return values
    def render(self,source,saved,*,details=False):
        row=dict(source.base)
        if saved and saved['verified_source_hash']==source.fingerprint:
            row.update({k:v for k,v in saved['payload'].items() if details or k not in {'exchange_trades','lot_accounting'}})
            row['economicsPersisted']=True
            row['economicsAsOf']=saved['verified_at'] or saved['attempted_at']
        row['economicsStatus']='READY' if saved and saved['ready'] else 'PENDING'
        return row
    def apply(self,account_id,source,*,details=False):
        self.ensure(account_id,source)
        return self.render(source,self.get(account_id,source),details=details)
    def save(self,account_id,source,fresh,ready):
        allowed=CALCULATOR_KEYS if source.kind=='CALCULATOR' else ECONOMIC_KEYS
        payload={k:json_value(v) for k,v in fresh.items() if k in allowed and v is not None and v!={}}
        if ready and source.kind!='CALCULATOR':payload['history_warning']=fresh.get('history_warning')
        with self.database.connect() as db:
            # Existing non-null evidence survives partial/unavailable responses.
            db.execute('''UPDATE completed_economic_snapshots SET
                payload=CASE WHEN verified_source_hash=source_hash THEN payload ELSE '{}'::jsonb END || %s,
                verified_source_hash=source_hash,ready=%s,attempted_at=now(),
                verified_at=CASE WHEN %s THEN now() ELSE verified_at END,
                next_retry_at=now()+interval '30 seconds',last_error=NULL
                WHERE exchange_connection_id=%s AND kind=%s AND entity_id=%s AND symbol=%s AND cycle_number=%s
                  AND source_hash=%s AND NOT ready''',(Jsonb(payload),ready,ready,account_id,*source.key,source.fingerprint))
    def fail(self,account_id,source,error):
        with self.database.connect() as db:
            db.execute('''UPDATE completed_economic_snapshots SET attempted_at=now(),
                next_retry_at=now()+interval '30 seconds',last_error=%s
                WHERE exchange_connection_id=%s AND kind=%s AND entity_id=%s AND symbol=%s AND cycle_number=%s
                  AND source_hash=%s AND NOT ready''',(str(error)[:1000],account_id,*source.key,source.fingerprint))


def read_grid_archive(database,account):
    store=CompletedStore(database)
    sources=[s for s in collect(database,account) if s.kind!='CALCULATOR']
    values=store.prepare(str(account['id']),sources)
    rows=[store.render(s,values[s.key]) for s in sources]
    return sorted(rows,key=lambda row:row['stopped_at'].timestamp() if row.get('stopped_at') else float('-inf'),reverse=True)[:100]


def read_calculator_archive(database,account):
    store=CompletedStore(database)
    sources=[s for s in collect(database,account) if s.kind=='CALCULATOR']
    values=store.prepare(str(account['id']),sources)
    rows=[store.render(s,values[s.key]) for s in sources]
    return {'items':rows,'historyStatus':'READY' if all(r['economicsStatus']=='READY' for r in rows) else 'LOADING','historyWarning':None}


def is_ready(source,row):
    if source.kind=='CALCULATOR':
        return row.get('net') is not None and not row.get('partialClose')
    # Ordinary repository rows don't carry exchange; accept the proven native
    # status, never a default amount or a partial aggregate of missing legs.
    return ((row.get('market_pnl_status')=='READY' and row.get('net_pnl_market_usdt') is not None)
            or (row.get('pnl_breakdown_status')=='READY' and row.get('net_pnl_usdt') is not None))


@contextmanager
def read_client(worker,account):
    with worker._client(str(account['user_id']),connection_id=str(account['id'])) as client:
        # One dedicated archive thread; it may queue without delaying trading.
        client._request_budget.role='app'
        client._background_history=True
        http=client._client
        def readonly(request):
            if request.method!='GET':raise RuntimeError('Completed archive verification is GET-only')
        http.event_hooks['request'].append(readonly)
        yield client


def stored_receipt_result(worker,account,source):
    """Use already verified exact receipts before any native history download."""
    from .api import _binance_grid_market_history,_bybit_grid_exact_history
    from .calculator_history import calculator_history_items
    ids=source.raw.get('closing_order_ids') if source.kind=='LONG' else [source.raw.get('final_close_order_id')]
    ids=[str(value) for value in (ids or []) if value]
    if not ids:return None
    with worker.database.connect() as db:
        trades=[r['payload'] for r in db.execute('''SELECT payload FROM exchange_closed_trade_archive
            WHERE exchange_connection_id=%s AND symbol=%s AND order_id=ANY(%s)''',
            (account['id'],source.base['symbol'],ids)).fetchall()]
    if set(ids)!={str(row['orderId']) for row in trades}:return None
    if source.kind=='CALCULATOR':row=calculator_history_items([source.raw],trades,account['exchange'])[0]
    else:
        enrich=_binance_grid_market_history if account['exchange']=='BINANCE' else _bybit_grid_exact_history
        row=enrich([source.raw],{'closedTrades':trades,'historyStatus':'READY','marketNetBasis':'BNB_MARK_AT_RECONCILIATION'})[0]
        row['exchange_trades']=trades
        valuations=[t['feeValuation'] for t in trades if t.get('feeValuation')]
        if valuations:
            row['bnb_mark_price']=valuations[0]['price'];row['bnb_mark_time']=valuations[0].get('time')
    return row if is_ready(source,row) else None


def reconcile_source(worker,account,source):
    from .dashboard import _build_closed_trades,_market_net
    from .grid_neutral_history import completed_neutral_row
    from .calculator_history import calculator_history_items
    from .api import _binance_grid_market_history,_bybit_grid_exact_history
    if source.kind=='CALCULATOR' and source.raw['status']=='ENTRY_CANCELLED':
        return source.base,True
    if source.kind=='LONG' and not source.raw.get('closing_order_ids'):
        # No native closed-leg identity: no repeated account-wide history read,
        # and no fabricated zero NET for an unexecuted/failed start.
        return {**source.base,'market_pnl_status':'NOT_APPLICABLE','history_warning':source.raw.get('error_text')},True
    if source.kind!='SIGNED':
        stored=stored_receipt_result(worker,account,source)
        if stored is not None:return stored,True
    with read_client(worker,account) as client:
        if source.kind=='SIGNED':
            row=completed_neutral_row(account,source.raw,source.orders,client)
        else:
            if account['exchange']=='BYBIT' and (source.raw.get('started_at') or source.raw.get('created_at')) and source.completed_at:
                start=source.raw.get('started_at') or source.raw['created_at']
                history=client.closed_pnl_range(since_ms=int(start.timestamp()*1000),until_ms=int(source.completed_at.timestamp()*1000),symbol=source.base['symbol'])
            else:history=client.closed_pnl_for_symbol(source.base['symbol'])
            trades,_=_build_closed_trades(history)
            archive={'closedTrades':trades,'historyStatus':'READY'}
            if account['exchange']=='BINANCE':
                mark=client.mark_price('BNBUSDT') if any((r.get('feeByAsset') or {}).get('BNB') for r in history.get('list',[])) else None
                bnb=Decimal(str(mark['price'])) if mark else None
                raw=sorted(history.get('list',[]),key=lambda r:Decimal(str(r.get('updatedTime') or r.get('createdTime') or 0)),reverse=True)
                for trade,fact in zip(trades,raw):trade['netPnlMarketUsdt'],trade['feeMarketUsdt']=_market_net(fact,bnb)
                archive['marketNetBasis']='BNB_MARK_AT_RECONCILIATION' if mark else 'ACTUAL_USDT_FEES'
            if source.kind=='CALCULATOR':row=calculator_history_items([source.raw],trades,account['exchange'])[0]
            else:
                enrich=_binance_grid_market_history if account['exchange']=='BINANCE' else _bybit_grid_exact_history
                row=enrich([source.raw],archive)[0]
                row['exchange_trades']=[trade for trade in trades if str(trade.get('orderId')) in set(map(str,source.raw.get('closing_order_ids') or []))]
                from .grid_accounting import completed_cycle_accounting,accounting_unavailable
                from .grid_ledger import Scope
                from .repositories import GridRepository
                report=GridRepository(worker.database).cycle_report(
                    str(account['user_id']),str(account['id']),source.key[1],source.key[2],source.key[3])
                if report:
                    try:
                        row['lot_accounting']=completed_cycle_accounting(Scope(account['exchange'],str(account['id']),*source.key[1:]),report,client)
                    except Exception as exc:row['lot_accounting']=accounting_unavailable(exc)

            if account['exchange']=='BINANCE' and mark:
                row['bnb_mark_price'],row['bnb_mark_time']=mark['price'],mark.get('time')
        return row,is_ready(source,row)


def process_once(worker,verify=reconcile_source):
    store=CompletedStore(worker.database)
    with worker.database.connect() as db:
        accounts=db.execute('''SELECT a.* FROM exchange_connections a WHERE a.exchange IN ('BINANCE','BYBIT')
            -- a key the exchange rejected (expired 33004 / 10003) is not polled; a re-verified key resumes.
            AND a.verification_status IS DISTINCT FROM 'key_expired' AND a.verification_status IS DISTINCT FROM 'reconnect_required' AND (
            EXISTS(SELECT 1 FROM grid_runs g JOIN grid_run_symbols s ON s.run_id=g.id WHERE g.exchange_connection_id=a.id AND s.status IN ('STOPPED','STOPPED_BY_SL','ERROR')) OR
            EXISTS(SELECT 1 FROM grid_runs g JOIN grid_completed_cycles c ON c.run_id=g.id WHERE g.exchange_connection_id=a.id) OR
            EXISTS(SELECT 1 FROM neutral_grid_runs n WHERE n.exchange_connection_id=a.id AND n.status IN ('STOPPED','RESTARTING')) OR
            EXISTS(SELECT 1 FROM calculator_orders c WHERE c.exchange_connection_id=a.id AND c.status IN ('COMPLETED_TP','COMPLETED_SL','COMPLETED_MANUAL','CLOSED_EXTERNALLY','ENTRY_CANCELLED'))) ORDER BY a.id''').fetchall()
    candidates=[]
    for account in accounts:
        sources=collect(worker.database,account)
        values=store.prepare(str(account['id']),sources)
        for source in sources:
            saved=values[source.key]
            if not saved['ready'] and saved['next_retry_at']<=datetime.now(timezone.utc):
                candidates.append((saved['attempted_at'] or datetime.min.replace(tzinfo=timezone.utc),account,source))
    candidates.sort(key=lambda value:(value[0],-(value[2].completed_at.timestamp() if value[2].completed_at else 0)))
    for _,account,source in candidates:
        with worker.database.connect() as lock:
            key='completed-economics:'+str(account['id'])+':'+str(source.key)
            if not lock.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked',(key,)).fetchone()['locked']:continue
            current=store.get(str(account['id']),source)
            if current['ready']:continue
            try:
                fresh,ready=verify(worker,account,source)
                store.save(str(account['id']),source,fresh,ready)
            except Exception as exc:
                store.fail(str(account['id']),source,exc)
                LOG.warning('completed_reconciliation_pending kind=%s entity=%s',source.kind,source.key[1])
            return True
    return False


def run_forever(worker,poll_seconds):
    while not worker._shutdown_event.is_set():
        try:process_once(worker)
        except Exception:LOG.exception('completed_archive_background_failed')
        worker._shutdown_event.wait(poll_seconds)
