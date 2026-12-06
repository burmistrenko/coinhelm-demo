"""Separate research jobs. Only anonymous public Binance market-data reads."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from decimal import Decimal
import time
import uuid
from psycopg.types.json import Jsonb
from .historical_candles import CandleRepository,ConservativeDownloader,load_cached,MINUTE_MS
from .grid_opportunities import analyze,DEFAULT_STEPS,OFFSETS,DISCLAIMER

_EXECUTOR=ThreadPoolExecutor(max_workers=1,thread_name_prefix="grid-opportunities")


def public_report(row):
    return dict(id=str(row['id']),status=row['status'],inputs=row['inputs'],progress=row['progress'],
        result=row['result'],error=row['error'],createdAt=row['created_at'].isoformat(),
        finishedAt=row['finished_at'].isoformat() if row['finished_at'] else None)


class OpportunityRepository:
    def __init__(self,database): self.database=database
    def create(self,user_id,account_id,inputs):
        identifier=str(uuid.uuid4())
        with self.database.connect() as c:
            row=c.execute("""INSERT INTO grid_opportunity_reports(id,user_id,exchange_connection_id,inputs)
                VALUES(%s,%s,%s,%s) RETURNING *""",(identifier,user_id,account_id,Jsonb(inputs))).fetchone()
        return public_report(row)
    def update(self,identifier,*,status=None,progress=None,result=None,error=None):
        with self.database.connect() as c:
            c.execute("""UPDATE grid_opportunity_reports SET status=COALESCE(%s,status),
                progress=COALESCE(%s,progress), result=COALESCE(%s,result),error=%s,
                finished_at=CASE WHEN %s IN ('COMPLETE','ERROR') THEN now() ELSE finished_at END
                WHERE id=%s""",(status,Jsonb(progress) if progress is not None else None,
                    Jsonb(result) if result is not None else None,error,status,identifier))
    def get(self,user_id,account_id,identifier):
        with self.database.connect() as c:
            row=c.execute("SELECT * FROM grid_opportunity_reports WHERE id=%s AND user_id=%s AND exchange_connection_id=%s",(identifier,user_id,account_id)).fetchone()
        return public_report(row) if row else None
    def history(self,user_id,account_id):
        with self.database.connect() as c:
            rows=c.execute("SELECT * FROM grid_opportunity_reports WHERE user_id=%s AND exchange_connection_id=%s ORDER BY created_at DESC LIMIT 20",(user_id,account_id)).fetchall()
        return [public_report(row) for row in rows]


class GridOpportunityService:
    def __init__(self,database,profiles,config):
        self.database=database; self.profiles=profiles; self.config=config; self.reports=OpportunityRepository(database)
    def account(self,user_id):
        account=self.profiles.exchange_connection(user_id)
        if not account or account['exchange']!='BINANCE': raise ValueError("Grid Opportunities is currently available on Binance Futures.")
        return account
    def start(self,user_id,symbols,steps,end_ms=None):
        account=self.account(user_id)
        end=int(time.time()*1000)//MINUTE_MS*MINUTE_MS if end_ms is None else end_ms
        if end%MINUTE_MS or end>int(time.time()*1000)//MINUTE_MS*MINUTE_MS or end<=30*86400000:
            raise ValueError("The end of the period must be the boundary of the closed minute.")
        inputs=dict(exchange='BINANCE',environment=f"USDT_M:{account['trading_mode']}:{self.config.exchange.binance_base_url_for(account['trading_mode'])}",
            symbols=list(dict.fromkeys(symbols)),stepsPercent=list(dict.fromkeys(str(Decimal(str(s)).normalize()) for s in steps)),offsets=[str(x) for x in OFFSETS],
            startTime=end-30*86400000,endTime=end,interval='1m',methodVersion='close-cell-v1')
        report=self.reports.create(user_id,str(account['id']),inputs)
        _EXECUTOR.submit(self.run,report['id'],inputs,account)
        return report
    def run(self,identifier,inputs,account):
        downloader=None
        def progress(update): self.reports.update(identifier,progress=update)
        try:
            self.reports.update(identifier,status='RUNNING',progress=dict(stage='VALIDATING'))
            base_url=self.config.exchange.binance_base_url_for(account['trading_mode'])
            settings=self.config.opportunities
            downloader=ConservativeDownloader(self.database,base_url,
                seconds_between_requests=settings.seconds_between_requests,
                weight_per_minute=settings.weight_per_minute,shared_budget_fraction=settings.shared_budget_fraction,
                timeout=self.config.exchange.request_timeout_seconds,progress=progress)
            # Serializes whole download jobs across processes, avoiding duplicate cache fills.
            with self.database.connect() as lock:
                lock.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('opportunity-job:'+base_url,))
                catalog=downloader.catalog()
                available={r['symbol'] for r in catalog if r.get('quoteAsset')=='USDT' and r.get('contractType')=='PERPETUAL' and r.get('status')=='TRADING'}
                if any(symbol not in available for symbol in inputs['symbols']):
                    raise ValueError("Select active Binance USDT perpetual contracts.")
                repository=CandleRepository(self.database); results=[]
                for symbol in inputs['symbols']:
                    progress(dict(stage='CACHE_CHECK',symbol=symbol,completedSymbols=len(results)))
                    rows,coverage=load_cached(repository,downloader,inputs['environment'],symbol,inputs['startTime'],inputs['endTime'],progress)
                    progress(dict(stage='CALCULATING',symbol=symbol,completedSymbols=len(results)))
                    prices=[r['close'] for r in rows]
                    results.append(dict(symbol=symbol,coverage=coverage,steps=analyze(prices,inputs['stepsPercent'],duration_days=Decimal(inputs['endTime']-inputs['startTime'])/86400000)))
                    progress(dict(stage='SYMBOL_COMPLETE',symbol=symbol,completedSymbols=len(results),coverage=coverage))
                result=dict(disclaimer=DISCLAIMER,methodVersion=inputs['methodVersion'],startTime=inputs['startTime'],endTime=inputs['endTime'],
                    endExclusive=True,anchorMethod='firstClose',observationsPerSymbol=len(rows),observedTransitionsPerSymbol=len(rows)-1,durationDays=str(Decimal(inputs['endTime']-inputs['startTime'])/86400000),
                    symbols=results,totalRequests=downloader.requests,
                    accountingInvariant='eligibleEntries = completedCycles + openOpportunitiesAtEnd',
                    rawInvariant='upCrossings + downCrossings = rawCrossings')
                self.reports.update(identifier,status='COMPLETE',progress=dict(stage='COMPLETE',completedSymbols=len(results)),result=result)
        except Exception as exc:
            message=str(exc) if isinstance(exc,ValueError) else "The calculation is not completed. Restarting uses already saved candles."
            self.reports.update(identifier,status='ERROR',error=message)
        finally:
            if downloader: downloader.close()
