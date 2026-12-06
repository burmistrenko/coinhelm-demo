"""Persistent closed-minute cache and serialized public-only Binance downloader."""
import hashlib
import json
import time
from decimal import Decimal, InvalidOperation
import httpx
from .exchange.request_budget import budget_for

MINUTE_MS=60000
PAGE_SIZE=1000


def missing_ranges(times,start_ms,end_ms):
    missing=[]; first=None
    for at in range(start_ms,end_ms,MINUTE_MS):
        if at not in times:
            if first is None: first=at
        elif first is not None:
            missing.append((first,at)); first=None
    if first is not None: missing.append((first,end_ms))
    return missing


def parse_candle(row,now_ms):
    try:
        at=int(row[0]); closed=int(row[6])
        values=[Decimal(str(row[i])) for i in (1,2,3,4,5)]
        o,h,l,c,v=values
        if at%MINUTE_MS or closed != at+MINUTE_MS-1 or closed>=now_ms or any(not x.is_finite() for x in values) or min(o,l,c)<=0 or h<max(o,l,c) or l>min(o,c) or v<0:
            raise ValueError
        return (at,closed,*map(str,values))
    except (IndexError,ValueError,TypeError,InvalidOperation):
        raise ValueError("Incorrect or unclosed Binance minute candle.") from None


class CandleRepository:
    def __init__(self,database): self.database=database
    def read(self,environment,symbol,start,end):
        with self.database.connect() as c:
            return list(c.execute("""SELECT open_time,close_time,open,high,low,close,volume
                FROM historical_market_candles WHERE exchange='BINANCE' AND market_environment=%s
                AND symbol=%s AND interval='1m' AND open_time >= %s AND open_time < %s ORDER BY open_time""",
                (environment,symbol,start,end)).fetchall())
    def save(self,environment,symbol,rows):
        with self.database.connect() as c:
            with c.cursor() as cursor:
                cursor.executemany("""INSERT INTO historical_market_candles
                    (exchange,market_environment,symbol,interval,open_time,close_time,open,high,low,close,volume)
                    VALUES ('BINANCE',%s,%s,'1m',%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT DO NOTHING""", [(environment,symbol,*row) for row in rows])


class ConservativeDownloader:
    def __init__(self,database,base_url,*,seconds_between_requests=1,weight_per_minute=300,
                 shared_budget_fraction=0.5,timeout=20,progress=lambda value:None):
        if seconds_between_requests<=0 or weight_per_minute<5 or not 0<shared_budget_fraction<1:
            raise ValueError("Invalid data loader request budget.")
        self.database=database; self.base_url=base_url.rstrip('/'); self.pause=seconds_between_requests
        self.weight_budget=weight_per_minute; self.fraction=shared_budget_fraction
        self.progress=progress; self.client=httpx.Client(timeout=timeout,follow_redirects=False)
        self.requests=0; self.shared_limit=None; self.last_shared_used=None
        self._request_budget=budget_for(True)
    def close(self): self.client.close()
    def get(self,path,params,weight):
        # Advisory lock spans the request; all analyzer processes share one budget.
        for attempt in range(3):
            with self.database.connect() as c:
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('market-download:'+self.base_url,))
                c.execute("INSERT INTO market_download_budgets(endpoint) VALUES (%s) ON CONFLICT DO NOTHING",(self.base_url,))
                state=c.execute("SELECT * FROM market_download_budgets WHERE endpoint=%s FOR UPDATE",(self.base_url,)).fetchone()
                now=time.time(); minute=int(now//60)*60
                used=state['used_weight'] if state['window_start']==minute else 0
                until=max(state['next_read_at'],state['paused_until'],minute+61 if used+weight>self.weight_budget else 0)
                wait=until-now
                if wait>0:
                    self.progress(dict(stage='WAITING_BUDGET',waitSeconds=round(wait,1)))
                    # Short sleeps keep each individual blocking interval bounded.
                    while wait>0:
                        time.sleep(min(wait,1)); wait=until-time.time()
                now=time.time(); minute=int(now//60)*60
                used=state['used_weight'] if state['window_start']==minute else 0
                c.execute("UPDATE market_download_budgets SET window_start=%s,used_weight=%s,next_read_at=%s WHERE endpoint=%s",(minute,used+weight,now+self.pause,self.base_url))
                self.requests+=1
                try:
                    self._request_budget.before("BINANCE", "GET", path, params, background=True)
                    response=self.client.get(self.base_url+path,params=params)
                    self._request_budget.observe("BINANCE", "GET", path, response)
                except httpx.TransportError:
                    if attempt<2: continue
                    raise ValueError("Failed to load Binance public candles; cache saved.") from None
                retry=0
                try: retry=max(0,float(response.headers.get('Retry-After','60')))
                except ValueError: retry=60
                used_header=response.headers.get('X-MBX-USED-WEIGHT-1M',response.headers.get('X-MBX-USED-WEIGHT'))
                try: shared_used=int(used_header) if used_header is not None else None
                except ValueError: shared_used=None
                self.last_shared_used=shared_used
                if response.status_code in (429,418):
                    c.execute("UPDATE market_download_budgets SET paused_until=GREATEST(paused_until,%s) WHERE endpoint=%s",(time.time()+retry,self.base_url))
                    if response.status_code==418:
                        c.commit()
                        raise ValueError(f"Binance has limited IP (418). Pause {retry:g} s; loaded candles are saved.")
                    self.progress(dict(stage='RATE_LIMIT_PAUSE',waitSeconds=retry))
                    continue
                if shared_used is not None and self.shared_limit and shared_used>=self.shared_limit*self.fraction:
                    c.execute("UPDATE market_download_budgets SET paused_until=GREATEST(paused_until,%s) WHERE endpoint=%s",(int(time.time()//60)*60+61,self.base_url))
                if response.status_code>=500 and attempt<2: continue
                if not response.is_success:
                    raise ValueError(f"Binance did not return public data (HTTP {response.status_code}); cache saved.")
                try: return response.json()
                except ValueError: raise ValueError("Binance returned incorrect JSON.") from None
        raise ValueError("Binance has limited downloads (429); re-analysis will continue from the cache.")
    def catalog(self):
        data=self.get('/fapi/v1/exchangeInfo',{},1)
        limits=[r for r in data.get('rateLimits',[]) if r.get('rateLimitType')=='REQUEST_WEIGHT' and r.get('interval')=='MINUTE' and r.get('intervalNum')==1]
        if not limits: raise ValueError("Binance has not confirmed the REQUEST_WEIGHT minute limit.")
        self.shared_limit=int(limits[0]['limit'])
        if self.last_shared_used is not None and self.last_shared_used>=self.shared_limit*self.fraction:
            with self.database.connect() as c:
                c.execute('UPDATE market_download_budgets SET paused_until=GREATEST(paused_until,%s) WHERE endpoint=%s',(int(time.time()//60)*60+61,self.base_url))
        return data.get('symbols',[])
    def candles(self,symbol,end_ms,start_ms=None):
        params=dict(symbol=symbol,interval='1m',limit=PAGE_SIZE,endTime=end_ms)
        if start_ms is not None: params['startTime']=start_ms
        return self.get('/fapi/v1/klines',params,5)


def load_cached(repository,downloader,environment,symbol,start,end,progress=lambda value:None):
    cached=repository.read(environment,symbol,start,end)
    cache_hits=len(cached); initial_requests=downloader.requests
    gaps=missing_ranges({r['open_time'] for r in cached},start,end)
    for first,last in gaps:
        cursor=first
        while cursor<last:
            raw=downloader.candles(symbol,last-1,cursor)
            if not isinstance(raw,list) or not raw: break
            rows=[parse_candle(row,int(time.time()*1000)) for row in raw]
            if any(not cursor<=row[0]<last for row in rows): raise ValueError("Candles are outside the requested range.")
            oldest=min(row[0] for row in rows)
            keep=[row for row in rows if first<=row[0]<last]
            repository.save(environment,symbol,keep)
            progress(dict(stage='DOWNLOADING',symbol=symbol,cachedBefore=cache_hits,requests=downloader.requests-initial_requests,oldestDownloaded=oldest))
            cursor=max(row[0] for row in rows)+MINUTE_MS
    rows=repository.read(environment,symbol,start,end)
    missing=missing_ranges({r['open_time'] for r in rows},start,end)
    expected=(end-start)//MINUTE_MS
    completeness=dict(expectedCandles=expected,candles=len(rows),cacheHits=cache_hits,
        downloadedCandles=len(rows)-cache_hits,requests=downloader.requests-initial_requests,
        complete=not missing,missingRanges=missing)
    if missing: raise ValueError(f"{symbol}: history incomplete ({len(rows)}/{expected}); comparison failed.")
    digest=hashlib.sha256(json.dumps([[r['open_time'],str(r['open']),str(r['close'])] for r in rows],separators=(',',':')).encode()).hexdigest()
    return rows,{**completeness,'datasetHash':digest}
