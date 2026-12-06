"""USD-M private stream at the current /private endpoint.

Events wake REST reconciliation. Exact TRADE fills may also be persisted;
duplicates are harmless and missing events are recovered by REST userTrades.
"""
import json
import re
import threading
import time
from typing import Any

from websockets.sync.client import connect

from .binance_futures import BinanceFuturesClient
from .request_budget import budget_for
from .bybit_stream import BybitPrivateEvent, BybitPrivateStream, BybitPrivateStreamSupervisor


class BinanceStreamError(RuntimeError):
    pass


def trade_from_event(body: dict[str, Any]) -> dict[str, Any] | None:
    row = body.get('o') or {}
    if body.get('e') != 'ORDER_TRADE_UPDATE' or row.get('x') != 'TRADE':
        return None
    required = ('s','t','i','n','N','rp','l','L','m','S','ps','T')
    if any(row.get(k) is None for k in required) or int(row['t']) < 0:
        return None
    from decimal import Decimal
    return {'symbol':row['s'],'id':row['t'],'orderId':row['i'],
            'commission':row['n'],'commissionAsset':row['N'],'realizedPnl':row['rp'],
            'qty':row['l'],'price':row['L'],'quoteQty':str(Decimal(row['l'])*Decimal(row['L'])),
            'maker':row['m'],'side':row['S'],'positionSide':row['ps'],'time':row['T']}


class BinancePrivateStream:
    def __init__(self, *, websocket_url: str, api_key: str, api_secret: str,
                 auth_window_ms: int, open_timeout_seconds: float,
                 rest_base_url: str | None = None, connect_factory=connect,
                 client_factory=BinanceFuturesClient, monotonic=time.monotonic,
                 keepalive_seconds: float = 30*60):
        origins = {'wss://fstream.binance.com/private':'https://fapi.binance.com',
                   'wss://demo-fstream.binance.com/private':'https://demo-fapi.binance.com'}
        if websocket_url not in origins:
            raise BinanceStreamError('Unsupported Binance private stream address.')
        self._url=websocket_url
        self._base=rest_base_url or origins[websocket_url]
        self._key,self._secret=api_key,api_secret
        self._window,self._timeout=auth_window_ms,open_timeout_seconds
        self._connect,self._client_factory=connect_factory,client_factory
        self._request_budget=budget_for(connect_factory is connect)
        self._monotonic,self._keepalive=monotonic,keepalive_seconds

    def _client(self):
        return self._client_factory(base_url=self._base,api_key=self._key,api_secret=self._secret,
                    recv_window_ms=self._window,timeout_seconds=self._timeout)

    @staticmethod
    def _key_from_response(body):
        key=body.get('listenKey')
        if not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z0-9_-]+',key):
            raise BinanceStreamError('Binance did not confirm the private stream key.')
        return key

    def probe(self):
        stop=threading.Event()
        self.listen(lambda _:None,stop,on_connected=stop.set)

    def listen(self,on_event,stop_event,on_connected=None):
        try:
            with self._client() as client:
                # USER_STREAM endpoints require the key header, not a signature.
                key=self._key_from_response(client._request('POST','/fapi/v1/listenKey',key_only=True))
                self._request_budget.before('BINANCE', 'CONNECT', '/private-stream')
                with self._connect(self._url+'/ws/'+key,open_timeout=self._timeout,
                        close_timeout=self._timeout,ping_interval=20) as websocket:
                    if on_connected:
                        on_connected()
                    next_keepalive=self._monotonic()+self._keepalive
                    while not stop_event.is_set():
                        if self._monotonic() >= next_keepalive:
                            renewed=self._key_from_response(client._request('PUT','/fapi/v1/listenKey',key_only=True))
                            if renewed != key:
                                raise BinanceStreamError('Binance stream key changed: reconnecting.')
                            next_keepalive=self._monotonic()+self._keepalive
                        try:
                            message=websocket.recv(timeout=1)
                        except TimeoutError:
                            continue
                        body=json.loads(message)
                        if not isinstance(body,dict):
                            raise BinanceStreamError('Invalid Binance event.')
                        event=body.get('e','')
                        if event == 'listenKeyExpired':
                            raise BinanceStreamError('Binance private stream has expired.')
                        if event in ('ORDER_TRADE_UPDATE','ACCOUNT_UPDATE','ACCOUNT_CONFIG_UPDATE','ALGO_UPDATE','CONDITIONAL_ORDER_TRIGGER_REJECT','MARGIN_CALL'):
                            on_event(BybitPrivateEvent(topic=event,data=(body,),creation_time_ms=body.get('E')))
                # Do not delete a listenKey: Binance shares it with other clients
                # using these credentials. Closing our socket leaves them intact.
        except Exception:
            # Never propagate a socket exception containing a secret listen URL.
            raise BinanceStreamError('Binance private stream is unavailable; reconnecting.') from None


def exchange_stream_factory(**kwargs):
    stream_type=BinancePrivateStream if kwargs['websocket_url'] in {'wss://fstream.binance.com/private','wss://demo-fstream.binance.com/private'} else BybitPrivateStream
    return stream_type(**kwargs)


class ExchangePrivateStreamSupervisor(BybitPrivateStreamSupervisor):
    def __init__(self, **kwargs):
        super().__init__(stream_factory=exchange_stream_factory,**kwargs)
