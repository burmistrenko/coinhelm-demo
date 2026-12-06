"""Binance USDT-M protocol mapped to CoinHelm's exchange snapshot contract.

Mapping field names does not make Binance account margin or realized PnL a
Bybit fact. Monetary amounts remain Decimal strings; writes are never retried
on an uncertain response. The caller reconciles by its saved client order ID.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import hmac
import calendar
import re
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

from .request_budget import budget_for

from .bybit import BybitError, _UNSET

ZERO = Decimal('0')
_TRADE_CACHE: dict[tuple[str, str, str], tuple[int, dict[int, dict[str, Any]]]] = {}
_TRADE_CACHE_LOCK = threading.RLock()
_TRADE_SYMBOL_LOCKS = {}
_HISTORY_READ_LOCK = threading.Lock()
_HISTORY_NEXT_READ = 0.0
_READ_PAUSES: dict[str, float] = {}
_READ_PAUSES_LOCK = threading.Lock()


def _owned_algo(row: dict[str, Any]) -> bool:
    return bool(re.fullmatch(r'(?:ch(?:sl|tp)[0-9a-f]{28}|chb(?:sl|tp)[0-9a-f]{27})', str(row.get('clientAlgoId') or '')))


def _retention_start_ms(now_ms: int) -> int:
    now = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
    year, month_zero = divmod(now.year * 12 + now.month - 1 - 3, 12)
    oldest = now.replace(year=year, month=month_zero + 1,
                         day=min(now.day, calendar.monthrange(year, month_zero + 1)[1]))
    return int(oldest.timestamp() * 1000)



# Worker pass memo: how long an identical read stays reusable inside one coin's pass.
from .pass_memo import PASS_MEMO_SECONDS, SETTINGS_MEMO_SECONDS, fresh_reads  # shared with Bybit
SETTINGS_READS = frozenset({'/fapi/v1/symbolConfig', '/fapi/v1/leverageBracket', '/fapi/v1/accountConfig',
                            '/fapi/v1/commissionRate', '/fapi/v1/exchangeInfo'})
SETTINGS_WRITES = frozenset({'/fapi/v1/leverage', '/fapi/v1/marginType', '/fapi/v1/positionSide/dual',
                             '/fapi/v1/multiAssetsMargin'})


class BinanceFuturesError(BybitError):
    pass


def _decimal(value: Any) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise BinanceFuturesError('Binance returned an invalid numeric value.')
    return result


def _rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise BinanceFuturesError('Binance returned an invalid data list.')
    return value


def _order(row: dict[str, Any]) -> dict[str, Any]:
    algo = 'algoId' in row
    qty = _decimal(row.get('quantity' if algo else 'origQty') or '0')
    filled = _decimal(row.get('executedQty') or '0')
    statuses = {'NEW': 'New', 'PARTIALLY_FILLED': 'PartiallyFilled', 'FILLED': 'Filled',
                'CANCELED': 'Cancelled', 'CANCELLED': 'Cancelled', 'EXPIRED': 'Cancelled',
                'EXPIRED_IN_MATCH': 'Cancelled', 'REJECTED': 'Rejected', 'FINISHED': 'Filled'}
    return {
        **row, 'orderId': ('algo:' + str(row['algoId'])) if algo else str(row['orderId']),
        'orderLinkId': str(row.get('clientAlgoId' if algo else 'clientOrderId') or ''),
        'orderStatus': statuses.get(row.get('algoStatus' if algo else 'status'), 'Unknown'),
        'side': 'Buy' if row.get('side') == 'BUY' else 'Sell',
        'orderType': str(row.get('orderType' if algo else 'type') or '').title(),
        'timeInForce': 'PostOnly' if row.get('timeInForce') == 'GTX' else row.get('timeInForce'),
        'qty': str(qty), 'cumExecQty': str(filled), 'leavesQty': str(max(ZERO, qty - filled)),
        'cumExecValue': str(row.get('cumQuote') or '0'), 'avgPrice': str(row.get('avgPrice') or '0'),
        'reduceOnly': row.get('reduceOnly') is True or row.get('closePosition') is True,
        'createdTime': str(row.get('createTime' if algo else 'time') or row.get('updateTime') or ''),
        'updatedTime': str(row.get('updateTime') or ''),
        'triggerPrice': str(row.get('triggerPrice') or row.get('stopPrice') or ''),
        'stopOrderType': {'STOP_MARKET': 'StopLoss', 'STOP': 'StopLoss',
                          'TAKE_PROFIT_MARKET': 'TakeProfit', 'TAKE_PROFIT': 'TakeProfit'}.get(
                              row.get('orderType' if algo else 'type'), ''),
    }


class BinanceMarketClient:
    exchange = 'BINANCE'

    def __init__(self, *, base_url: str, timeout_seconds: float,
                 client: httpx.Client | None = None, **_: Any) -> None:
        self._base_url = base_url.rstrip('/')
        self._client = client or httpx.Client(timeout=timeout_seconds, follow_redirects=False)
        self._owns_client = client is None
        self._request_budget = budget_for(self._owns_client)
        self._cache: dict[str, Any] = {}

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None,
                 *, signed: bool = False, key_only: bool = False) -> Any:
        # shared memo of reads inside one coin's pass (exchange/pass_memo.py).
        from . import pass_memo
        fetch = lambda: self._request_exchange(method, path, params, signed=signed, key_only=key_only)
        if method != 'GET':
            pass_memo.written(self, path, SETTINGS_READS, SETTINGS_WRITES)
            return fetch()
        return pass_memo.read(self, 'BINANCE', path, params, signed, fetch, SETTINGS_READS)

    def _memo_fresh(self, path: str, params: dict[str, Any]) -> bool:
        from . import pass_memo
        return pass_memo.fresh(self, path, params)

    def _request_exchange(self, method: str, path: str, params: dict[str, Any] | None = None,
                          *, signed: bool = False, key_only: bool = False) -> Any:
        reading = method == 'GET'
        if reading:
            with _READ_PAUSES_LOCK:
                paused = time.monotonic() < _READ_PAUSES.get(self._base_url, 0)
            if paused:
                raise BinanceFuturesError('Binance temporarily rate-limited requests. Waiting for an allowed retry.', rejected=False, ret_code=-1003)
            if getattr(self, '_background_history', False):
                global _HISTORY_NEXT_READ
                with _HISTORY_READ_LOCK:
                    wait = max(0.0, _HISTORY_NEXT_READ - time.monotonic())
                    _HISTORY_NEXT_READ = max(_HISTORY_NEXT_READ, time.monotonic()) + 0.5
                if wait:
                    time.sleep(wait)
                with _READ_PAUSES_LOCK:
                    paused = time.monotonic() < _READ_PAUSES.get(self._base_url, 0)
                if paused:
                    raise BinanceFuturesError('Binance temporarily rate-limited requests. Waiting for an allowed retry.', rejected=False, ret_code=-1003)
        for attempt in range(2 if reading else 1):
            self._request_budget.before("BINANCE", method, path, params,
                background=bool(getattr(self, "_background_history", False)))
            values = dict(params or {})
            headers = {}
            if signed:
                values.update(timestamp=self._clock_ms() + self._offset_ms,
                              recvWindow=self._recv_window_ms)
                query = urlencode(values)
                values['signature'] = hmac.new(self._api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
                headers['X-MBX-APIKEY'] = self._api_key
            if key_only:
                headers['X-MBX-APIKEY'] = self._api_key
            try:
                response = self._client.request(method, self._base_url + path, params=values, headers=headers)
                self._request_budget.observe("BINANCE", method, path, response)
            except httpx.TransportError as exc:
                if reading and attempt == 0:
                    continue
                raise BinanceFuturesError('No response received from Binance. The order status needs verification.', rejected=False) from exc
            try:
                # Binance encodes tier rates as JSON numbers. Preserve their
                # decimal text at the native boundary for strict budget math.
                data = response.json(parse_float=str) if path == '/fapi/v1/leverageBracket' else response.json()
            except ValueError as exc:
                raise BinanceFuturesError('Binance returned an invalid response. The order status needs verification.') from exc
            code = data.get('code') if isinstance(data, dict) else None
            if response.status_code in (418, 429) or code in (-1003, -1015):
                try:
                    pause = max(0.0, float(response.headers.get('Retry-After', '300')))
                except (ValueError, TypeError):
                    pause = 300.0  # Existing history retry fallback, not an exchange limit.
                with _READ_PAUSES_LOCK:
                    _READ_PAUSES[self._base_url] = max(_READ_PAUSES.get(self._base_url, 0), time.monotonic() + pause)
            if signed and code == -1021 and reading and attempt == 0:
                before = self._clock_ms()
                server = self._request_exchange('GET', '/fapi/v1/time')
                self._offset_ms = int(server['serverTime']) - (before + self._clock_ms()) // 2
                continue
            if response.status_code >= 500 and reading and attempt == 0:
                continue
            if not response.is_success or (isinstance(code, int) and code < 0):
                messages = {-1003: 'Binance temporarily rate-limited requests. History will continue after a pause.',
                            -4421: 'Binance limited this subaccount to leverage of at most 5×. The selected leverage exceeds the limit; set no more than 5× in CoinHelm or check the restriction with Binance.',
                            -4509: 'Binance requires an open position for closePosition protection.',
                            -2019: 'Insufficient available margin on Binance.',
                            -5022: 'Binance rejected PostOnly: the order would execute as taker.',
                            -2021: 'Binance rejected TP/SL: the level has already been reached.',
                            -2013: 'Binance found no order with this ID.',
                            -2011: 'Binance did not confirm the order cancellation.',
                            -1121: 'Ticker not found on Binance.',
                            -1021: 'Binance rejected the request time; retry after synchronization.',
                            -2015: 'Binance rejected the key, Futures permissions or server IP.'}
                uncertain = response.status_code >= 500 or code in (-1006, -1007, -1003, -1015) or response.status_code in (418, 429)
                message = messages.get(code, 'Binance rejected the request. Check the account state and retry.')
                if reading and signed and path == '/fapi/v3/account' and code in (-2014, -2015, -2017):
                    from .interface import connection_rejected
                    message = connection_rejected(self, 'reconnect_required',
                        'Binance denied access to the Futures account. Check the key, permissions and IP.')
                if isinstance(code, int):
                    message += f' Binance code: {code}; {method} {path}.'
                raise BinanceFuturesError(message,
                                          rejected=not uncertain, ret_code=code,
                                          retry_after_seconds=pause if response.status_code in (418, 429) or code in (-1003, -1015) else None)
            return data
        raise BinanceFuturesError('Binance is temporarily unavailable.')

    def _public(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if getattr(self, '_dashboard_poll', False):
            return self._dashboard_read(path, params, signed=False)
        return self._request('GET', path, params)

    def klines(self, symbol: str, interval: str, limit: int,
               *, start_ms: int | None = None, end_ms: int | None = None) -> dict[str, Any]:
        intervals = {'1': '1m', '3': '3m', '5': '5m', '15': '15m', '30': '30m',
                     '60': '1h', '120': '2h', '240': '4h', '360': '6h', '720': '12h',
                     'D': '1d', 'W': '1w', 'M': '1M'}
        params = {'symbol': symbol, 'interval': intervals[interval], 'limit': limit}
        if start_ms is not None:
            params['startTime'] = start_ms
        if end_ms is not None:
            params['endTime'] = end_ms
        candles = self._public('/fapi/v1/klines', params)
        if not isinstance(candles, list):
            raise BinanceFuturesError('Binance returned no candles.')
        return {'list': [[str(row[i]) for i in (0, 1, 2, 3, 4, 5, 7)] for row in reversed(candles)]}

    def contract_catalog(self) -> list[dict[str, Any]]:
        """Raw contract metadata without per-symbol funding requests."""
        return self._public('/fapi/v1/exchangeInfo')['symbols']

    def historical_contracts(self, symbols: tuple[str, ...]) -> list[dict[str, Any]]:
        return [{
            'symbol': row['symbol'], 'listing_ms': row.get('onboardDate'),
            'delivery_ms': row.get('deliveryDate'), 'trading': row.get('status') == 'TRADING',
            'usdt_perpetual': (row.get('contractType') == 'PERPETUAL'
                               and row.get('quoteAsset') == row.get('marginAsset') == 'USDT'),
        } for row in _rows(self.contract_catalog()) if row.get('symbol') in symbols]

    def historical_trade_candles(self, symbol: str, limit: int, *,
                                 start_ms: int, end_ms: int) -> dict[str, Any]:
        return self.klines(symbol, '60', limit, start_ms=start_ms, end_ms=end_ms)

    def historical_funding_rates(self, symbol: str, start_ms: int, end_ms: int,
                                 limit: int) -> list[tuple[Any, Any]]:
        rows = _rows(self._public('/fapi/v1/fundingRate', {
            'symbol': symbol, 'startTime': start_ms, 'endTime': end_ms, 'limit': limit,
        }))
        if any(row.get('symbol') != symbol for row in rows):
            raise BinanceFuturesError('Binance funding history symbol mismatch.')
        return [(row.get('fundingTime'), row.get('fundingRate')) for row in rows]

    def instrument_info(self, symbol: str) -> dict[str, Any]:
        if 'instruments' not in self._cache:
            self._cache['instruments'] = self._public('/fapi/v1/exchangeInfo')
            self._cache['funding'] = _rows(self._public('/fapi/v1/fundingInfo'))
        item = next((row for row in self._cache['instruments']['symbols'] if row['symbol'] == symbol), None)
        if not item:
            return {'list': []}
        filters = {row['filterType']: row for row in item['filters']}
        lot, market = filters['LOT_SIZE'], filters['MARKET_LOT_SIZE']
        adjusted = next((row for row in self._cache['funding'] if row['symbol'] == symbol), {})
        if adjusted.get('fundingIntervalHours') is not None:
            interval_minutes = int(adjusted['fundingIntervalHours']) * 60
        else:
            mark = self._public('/fapi/v1/premiumIndex', {'symbol': symbol})
            funding = _rows(self._public('/fapi/v1/fundingRate', {'symbol': symbol, 'limit': 1}))
            if not funding:
                raise BinanceFuturesError('Binance did not confirm the funding interval for this pair.')
            interval_ms = int(mark['nextFundingTime']) - int(funding[-1]['fundingTime'])
            if interval_ms <= 0 or interval_ms % 60000:
                raise BinanceFuturesError('Binance did not confirm the current funding interval.')
            interval_minutes = interval_ms // 60000
        return {'list': [{**item, 'status': 'Trading' if item['status'] == 'TRADING' else item['status'],
                          'settleCoin': item['marginAsset'],
                          'exchange': 'BINANCE', 'fundingInterval': str(interval_minutes),
                          'priceFilter': filters['PRICE_FILTER'],
                          'lotSizeFilter': {'qtyStep': lot['stepSize'], 'minOrderQty': lot['minQty'],
                                            'maxOrderQty': lot['maxQty'], 'maxMktOrderQty': market['maxQty'],
                                            'minNotionalValue': filters['MIN_NOTIONAL']['notional']},
                          'marketLotSizeFilter': market}]}

    def ticker(self, symbol: str | None = None) -> dict[str, Any]:
        params = {'symbol': symbol} if symbol else {}
        def as_rows(value):
            return _rows(value if isinstance(value, list) else [value])
        price = as_rows(self._public('/fapi/v1/ticker/24hr', params))
        books = {row['symbol']: row for row in as_rows(self._public('/fapi/v1/ticker/bookTicker', params))}
        marks = {row['symbol']: row for row in as_rows(self._public('/fapi/v1/premiumIndex', params))}
        return {'list': [{**row, 'lastPrice': row['lastPrice'], 'bid1Price': books[row['symbol']]['bidPrice'],
                          'ask1Price': books[row['symbol']]['askPrice'], 'markPrice': marks[row['symbol']]['markPrice'],
                          'fundingRate': marks[row['symbol']]['lastFundingRate'],
                          'nextFundingTime': str(marks[row['symbol']]['nextFundingTime']),
                          'price24hPcnt': str(_decimal(row['priceChangePercent']) / 100),
                          'turnover24h': row['quoteVolume'], 'volume24h': row['volume'],
                          'highPrice24h': row['highPrice'], 'lowPrice24h': row['lowPrice']}
                         for row in price if row['symbol'].endswith('USDT') and row['symbol'] in books and row['symbol'] in marks]}

    def tickers(self) -> dict[str, Any]:
        return self.ticker()

    def tickers_for_symbols(self, symbols) -> dict[str, Any]:
        from .request_budget import binance_weight
        symbols=sorted(set(symbols))
        if not symbols:return {'list':[]}
        paths=('/fapi/v1/ticker/24hr','/fapi/v1/ticker/bookTicker','/fapi/v1/premiumIndex')
        single=sum(binance_weight(path,{'symbol':symbols[0]}) for path in paths)
        bulk=sum(binance_weight(path,{}) for path in paths)
        rows=([row for symbol in symbols for row in self.ticker(symbol)['list']]
              if len(symbols)*single<=bulk else self.tickers()['list'])
        return {'list':[row for row in rows if row['symbol'] in symbols]}

    def mark_price(self, symbol: str) -> dict[str, str]:
        row = self._public('/fapi/v1/premiumIndex', {'symbol': symbol})
        price = _decimal(row.get('markPrice'))
        if row.get('symbol') != symbol or price <= ZERO:
            raise BinanceFuturesError(f'Binance did not confirm Mark Price {symbol}.')
        return {'symbol': symbol, 'price': str(price), 'time': str(row.get('time') or '')}

    def orderbook(self, symbol: str, limit: int = 50) -> dict[str, Any]:
        supported = next((size for size in (5, 10, 20, 50, 100, 500, 1000) if size >= limit), 1000)
        book = self._public('/fapi/v1/depth', {'symbol': symbol, 'limit': supported})
        return {'b': book['bids'][:limit], 'a': book['asks'][:limit], 'ts': book.get('T', book.get('E', ''))}

    def open_interest(self, symbol: str, interval: str = '5min', limit: int = 2) -> dict[str, Any]:
        rows = _rows(self._public('/futures/data/openInterestHist', {'symbol': symbol, 'period': interval, 'limit': limit}))
        return {'list': [{'openInterest': row['sumOpenInterest'], 'timestamp': str(row['timestamp'])} for row in reversed(rows)]}


class BinanceFuturesClient(BinanceMarketClient):
    def __init__(self, *, api_key: str, api_secret: str, recv_window_ms: int,
                 clock_ms: Callable[[], int] | None = None,
                 execution_sink: Callable[[list[dict[str, Any]]], None] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._api_key, self._api_secret = api_key, api_secret
        self._recv_window_ms = recv_window_ms
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._offset_ms = 0
        self._execution_sink = execution_sink

    def assert_neutral_demo(self):
        if self._base_url!='https://demo-fapi.binance.com':
            raise BinanceFuturesError('Neutral is allowed only on demo-fapi.binance.com.',rejected=True)

    def assert_neutral_environment(self, mode):
        if mode == 'DEMO':
            self.assert_neutral_demo()
        elif mode != 'LIVE' or self._base_url != 'https://fapi.binance.com':
            raise BinanceFuturesError('Binance did not confirm the address for the selected Neutral mode.', rejected=True)

    def neutral_ticker(self, symbol):
        return self.ticker(symbol)

    def neutral_position(self, symbol):
        # V3 omits flat symbols. V2 explicitly proves a zero BOTH position;
        # absence is never turned into a fabricated flat row.
        raw=_rows(self._get('/fapi/v2/positionRisk',{'symbol':symbol}))
        configs=_rows(self._get('/fapi/v1/symbolConfig',{'symbol':symbol}))
        config=next((r for r in configs if r.get('symbol')==symbol),None)
        if len(raw)!=1 or raw[0].get('symbol')!=symbol or raw[0].get('positionSide')!='BOTH' or not config:
            raise BinanceFuturesError('Binance did not confirm the exact Neutral One-way snapshot.',rejected=True)
        row=raw[0];qty=_decimal(row['positionAmt'])
        return {'list':[{**row,'side':'Buy' if qty>0 else 'Sell' if qty<0 else '',
            'size':str(abs(qty)),'positionIdx':0,'avgPrice':row['entryPrice'],
            'markPrice':row['markPrice'],'unrealisedPnl':row['unRealizedProfit'],
            'liqPrice':row['liquidationPrice'] if qty else '',
            'leverage':str(config['leverage']),
            'marginMode':'ISOLATED_MARGIN' if config.get('marginType')=='ISOLATED' else 'REGULAR_MARGIN'}]}

    def _neutral_order_rows(self, rows):
        for row in rows:
            if row.get('positionSide')!='BOTH' or type(row.get('reduceOnly')) is not bool:
                raise BinanceFuturesError('Binance did not confirm the Neutral One-way/reduceOnly order.',rejected=True)
        return {'list':[{**_order(r),'positionIdx':0,'timeInForce':'PostOnly' if r.get('timeInForce')=='GTX' else r.get('timeInForce')} for r in rows]}

    def neutral_open_orders(self, symbol):
        if self._algos(symbol):
            raise BinanceFuturesError('The dedicated Neutral account has a foreign conditional order.',rejected=True)
        return self._neutral_order_rows(_rows(self._get('/fapi/v1/openOrders',{'symbol':symbol})))

    def neutral_positions(self):
        # Ownership only: no symbol-config/protection hydration for every symbol.
        rows=_rows(self._get('/fapi/v3/positionRisk'))
        return {'list':[dict(symbol=r['symbol'],size=str(abs(_decimal(r['positionAmt'])))) for r in rows]}

    def grid_margin_facts(self, symbols):
        """Read-only per-symbol funds report from one native USDT snapshot."""
        account = self._get('/fapi/v2/account')
        if account.get('multiAssetsMargin') is not False:
            raise BinanceFuturesError('Margin breakdown requires a confirmed Single-Asset mode.')
        rows = _rows(account.get('positions'))
        result = {}
        observed = self._clock_ms()
        for symbol in set(symbols):
            matches = [row for row in rows if row.get('symbol') == symbol and row.get('positionSide') == 'BOTH']
            if not symbol.endswith('USDT') or len(matches) != 1 or matches[0].get('isolated') is not True:
                continue
            row = matches[0]
            try:
                fields = {key: _decimal(row[key]) for key in
                          ('isolatedWallet', 'positionInitialMargin', 'openOrderInitialMargin')}
                quantity = _decimal(row['positionAmt'])
                if any(value < ZERO for value in fields.values()):
                    continue
            except (KeyError, ValueError, ArithmeticError, BinanceFuturesError):
                continue
            result[symbol] = dict(status='READY', source='BINANCE_ACCOUNT_V2', asOfMs=observed,
                positionAmt=str(quantity), **{key: str(value) for key, value in fields.items()},
                inWorkUsdt=str(fields['isolatedWallet'] + fields['openOrderInitialMargin']))
        return result

    def strategy_commitment(self, symbols):
        """Native per-symbol funds a strategy already holds:
        isolatedWallet + openOrderInitialMargin from one account V2
        snapshot. Symbols without an exact native row are omitted (caller keeps
        the full budget reserved)."""
        wanted = [s for s in set(symbols) if s]
        if not wanted:
            return {}
        facts = self.grid_margin_facts(wanted)
        return {symbol: _decimal(row['isolatedWallet']) + _decimal(row['openOrderInitialMargin'])
                for symbol, row in facts.items() if row.get('status') == 'READY'}

    def neutral_order_history(self, symbol, order_link_id):
        try:
            raw=self._get('/fapi/v1/order',{'symbol':symbol,'origClientOrderId':order_link_id})
        except BinanceFuturesError as exc:
            if exc.ret_code==-2013:return {'list':[]}
            raise
        return self._neutral_order_rows([raw])

    def neutral_admission(self, symbol):
        account=self.account_info()
        configs=_rows(self._get('/fapi/v1/symbolConfig',{'symbol':symbol}))
        config=next((r for r in configs if r.get('symbol')==symbol),{})
        disabled=config.get('isAutoAddMargin') is False or config.get('isAutoAddMargin')=='false'
        mode='ISOLATED_MARGIN' if config.get('marginType')=='ISOLATED' else 'REGULAR_MARGIN'
        return dict(marginMode=mode,leverage=str(config.get('leverage','')),openingAllowed=bool(
            len(configs)==1 and account.get('canTrade') is True and account.get('dualSidePosition') is False
            and account.get('multiAssetsMargin') is False and disabled and mode=='ISOLATED_MARGIN'),
            source='BINANCE_ACCOUNT_CONFIG_AND_SYMBOL_CONFIG')

    def neutral_retryable_rejection(self, error):
        return isinstance(error,BinanceFuturesError) and error.rejected and error.ret_code==-5022

    def neutral_retryable_cancel(self, row):
        # EXPIRED alone has several causes; never infer a maker rejection.
        return False

    def fee_discount_status(self, *, enable: bool = False) -> dict[str, Any]:
        """Demo fee burn is optional; unknown is never a zero balance or discount."""
        demo = self._base_url == 'https://demo-fapi.binance.com'
        try:
            return self._fee_discount_status(enable=enable and not demo)
        except BinanceFuturesError:
            if not demo:
                raise
            return {'feeBurn': None, 'discountRate': None,
                    'bnbBalance': None, 'bnbAvailableBalance': None,
                    'discountEligible': False, 'discountStatus': 'UNCONFIRMED',
                    'warnings': ['Demo: Binance did not confirm the BNB setting. Calculations use this demo account\'s fee without the expected discount.']}

    def _fee_discount_status(self, *, enable: bool = False) -> dict[str, Any]:
        """Only these credentials' Futures setting; no main-account inference."""
        warnings = []
        state = self._get('/fapi/v1/feeBurn')
        if type(state.get('feeBurn')) is not bool:
            raise BinanceFuturesError('Binance did not confirm the BNB discount state.')
        if enable and not state['feeBurn']:
            try:
                self._write('POST', '/fapi/v1/feeBurn', {'feeBurn': 'true'})
            except BinanceFuturesError:
                # Even an uncertain setting change is resolved by a read, never
                # by repeating the POST. Trading can still pay standard USDT fees.
                warnings.append('Enabling BNB discount requires verification.')
            state = self._get('/fapi/v1/feeBurn')
            if type(state.get('feeBurn')) is not bool:
                raise BinanceFuturesError('Binance did not confirm the BNB discount state.')
        # V3 account lists quote assets, not BNB. Use the documented V2 balance
        # endpoint, which returns all Futures assets including the fee wallet.
        assets = _rows(self._get('/fapi/v2/balance'))
        bnb = next((row for row in assets if row['asset'] == 'BNB'), None)
        balance = _decimal(bnb['balance']) if bnb else ZERO
        available = _decimal(bnb['availableBalance']) if bnb else ZERO
        if not state['feeBurn']:
            warnings.append('BNB discount is off: calculating with base fees.')
        if available <= ZERO:
            warnings.append('No BNB available for fees. Trading may pay them in USDT without a discount.')
        else:
            warnings.append('The BNB balance does not guarantee payment for all future trades. Calculations use base fees until the actual discount is confirmed.')
        return {'feeBurn': state['feeBurn'], 'discountRate': '0.10',
                'bnbBalance': str(balance), 'bnbAvailableBalance': str(available),
                'warnings': warnings, 'discountEligible': state['feeBurn'] and available > ZERO}

    def initialize(self) -> dict[str, Any]:
        self.account_info()
        return self.fee_discount_status(enable=True)

    def _dashboard_read(self, path: str, params: dict[str, Any] | None, *, signed: bool) -> Any:
        from ..binance_read_cache import TTL, snapshot
        if not getattr(self, '_dashboard_poll', False) or path not in TTL:
            return self._request('GET', path, params, signed=signed)
        identity = hashlib.sha256(self._api_key.encode()).hexdigest() if signed else 'public'
        key = (self._base_url, identity, path, tuple(sorted((params or {}).items())))
        result, as_of = snapshot(key, TTL[path], lambda: self._request('GET', path, params, signed=signed))
        self._dashboard_as_of = min(getattr(self, '_dashboard_as_of', as_of), as_of)
        return result

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._dashboard_read(path, params, signed=True)

    def _write(self, method: str, path: str, params: dict[str, Any]) -> Any:
        return self._request(method, path, params, signed=True)

    def account_info(self) -> dict[str, Any]:
        config = self._get('/fapi/v1/accountConfig')
        if config.get('dualSidePosition') is not False or config.get('multiAssetsMargin') is not False:
            raise BinanceFuturesError('Grid and Calculator on Binance require One-way Mode and Single-Asset USDT. Change the mode in Binance; CoinHelm does not switch it.')
        if config.get('canTrade') is not True:
            raise BinanceFuturesError('Binance did not confirm Futures trading access.')
        return {**config, 'marginMode': 'PER_SYMBOL', 'exchange': 'BINANCE'}

    def bnb_balance(self) -> dict[str, str]:
        """Fresh Futures fee-wallet balance; absence is not a confirmed zero."""
        assets = _rows(self._get('/fapi/v2/balance'))
        bnb = next((row for row in assets if row.get('asset') == 'BNB'), None)
        if bnb is None:
            raise BinanceFuturesError('Binance did not confirm the BNB balance.')
        return {'balance': str(_decimal(bnb['balance'])),
                'availableBalance': str(_decimal(bnb['availableBalance']))}

    def wallet_balance(self) -> dict[str, Any]:
        account = self._get('/fapi/v3/account')
        usdt = next((row for row in account['assets'] if row['asset'] == 'USDT'), None)
        if usdt is None:
            raise BinanceFuturesError('Binance did not return the Futures USDT wallet.')
        return {'exchange': 'BINANCE', 'list': [{'coin': [{**usdt, 'coin': 'USDT',
                  'equity': usdt['marginBalance'], 'unrealisedPnl': usdt['unrealizedProfit']}]}]}

    def symbol_margin_mode(self, symbol: str) -> str:
        rows = _rows(self._get('/fapi/v1/symbolConfig', {'symbol': symbol}))
        row = next((row for row in rows if row['symbol'] == symbol), None)
        mode = (row or {}).get('marginType')
        if mode not in ('ISOLATED', 'CROSSED'):
            raise BinanceFuturesError('Binance did not confirm the margin mode of this pair.')
        return 'ISOLATED_MARGIN' if mode == 'ISOLATED' else 'REGULAR_MARGIN'

    def margin_settings(self) -> dict[str, Any]:
        """Read all actual symbol settings in one request for the account editor."""
        configs = _rows(self._get('/fapi/v1/symbolConfig'))
        instruments = self._request('GET', '/fapi/v1/exchangeInfo')['symbols']
        options = sorted(row['symbol'] for row in instruments if row.get('status')=='TRADING'
                         and row.get('marginAsset')=='USDT' and row.get('contractType')=='PERPETUAL')
        allowed = set(options)
        modes = {'ISOLATED':'ISOLATED_MARGIN','CROSSED':'REGULAR_MARGIN'}
        items = [{'symbol':row['symbol'],'marginMode':modes[row['marginType']]}
                 for row in configs if row.get('symbol') in allowed and row.get('marginType') in modes]
        return {'options':options,'items':items}

    def instrument_info(self, symbol: str) -> dict[str, Any]:
        result = super().instrument_info(symbol)
        if not result['list']:
            return result
        brackets = _rows(self._get('/fapi/v1/leverageBracket', {'symbol': symbol}))
        item = next((row for row in brackets if row['symbol'] == symbol), None)
        if not item or not item.get('brackets'):
            raise BinanceFuturesError('Binance did not confirm the allowed leverage.')
        result['list'][0]['leverageFilter'] = {'minLeverage': '1', 'leverageStep': '1',
                                              'maxLeverage': str(max(row['initialLeverage'] for row in item['brackets']))}
        result['list'][0]['leverageBrackets'] = item['brackets']
        return result

    def _algos(self, symbol: str = '') -> list[dict[str, Any]]:
        return _rows(self._get('/fapi/v1/openAlgoOrders', {'symbol': symbol} if symbol else {}))

    def positions(self) -> dict[str, Any]:
        return self._positions('')

    def position(self, symbol: str) -> dict[str, Any]:
        return self._positions(symbol)

    def _positions(self, symbol: str) -> dict[str, Any]:
        rows = _rows(self._get('/fapi/v3/positionRisk', {'symbol': symbol} if symbol else {}))
        configs = {row['symbol']: row for row in _rows(self._get('/fapi/v1/symbolConfig', {'symbol': symbol} if symbol else {}))}
        active_symbols=sorted({row['symbol'] for row in rows if _decimal(row['positionAmt'])!=ZERO})
        if getattr(self,'_dashboard_poll',False) and not symbol:
            from .request_budget import binance_weight
            per_symbol=binance_weight('/fapi/v1/openAlgoOrders',{'symbol':active_symbols[0]}) if active_symbols else 0
            algos=([order for current in active_symbols for order in self._algos(current)]
                   if len(active_symbols)*per_symbol<=binance_weight('/fapi/v1/openAlgoOrders',{}) else self._algos(''))
        else:algos = self._algos(symbol)
        mapped = []
        for row in rows:
            quantity = _decimal(row['positionAmt'])
            direction = 'Buy' if quantity > ZERO else 'Sell' if quantity < ZERO else ''
            close_side = 'SELL' if quantity > ZERO else 'BUY'
            protections = [order for order in algos if order['symbol'] == row['symbol'] and order['side'] == close_side
                           and order.get('positionSide') == row.get('positionSide')
                           and (order.get('closePosition') is True or
                                (_owned_algo(order) and order.get('clientAlgoId','').startswith(('chbsl','chbtp'))
                                 and order.get('reduceOnly') is True and order.get('closePosition') is False
                                 and abs(quantity)>ZERO and _decimal(order.get('quantity','0'))>=abs(quantity)))]
            def trigger(kind):
                levels = [order['triggerPrice'] for order in protections if order['orderType'] == kind]
                if not levels:
                    return ''
                return str((max if quantity > ZERO else min)(map(_decimal, levels))) if kind == 'STOP_MARKET' else str((min if quantity > ZERO else max)(map(_decimal, levels)))
            def trigger_scope(kind):
                value=trigger(kind)
                if not value:return ''
                return ('FULL_POSITION' if any(o.get('closePosition') is True and o['orderType']==kind
                        and _decimal(o['triggerPrice'])==_decimal(value) for o in protections) else 'CURRENT_QUANTITY')
            config = configs.get(row['symbol'], {})
            margin_mode = 'ISOLATED_MARGIN' if config.get('marginType') == 'ISOLATED' else 'REGULAR_MARGIN'
            mapped.append({**row, 'size': str(abs(quantity)), 'side': direction,
                           'avgPrice': row['entryPrice'], 'unrealisedPnl': row['unRealizedProfit'],
                           'liqPrice': row['liquidationPrice'], 'leverage': str(config.get('leverage', '')),
                           'tradeMode': 1 if margin_mode == 'ISOLATED_MARGIN' else 0,
                           'marginMode': margin_mode,
                           'positionIdx': 0 if row.get('positionSide') == 'BOTH' else 1 if row.get('positionSide') == 'LONG' else 2,
                           'stopLoss': trigger('STOP_MARKET'), 'takeProfit': trigger('TAKE_PROFIT_MARKET'),
                           'stopLossScope': trigger_scope('STOP_MARKET'), 'takeProfitScope': trigger_scope('TAKE_PROFIT_MARKET')})
        return {'list': mapped}

    def open_orders(self) -> dict[str, Any]:
        return self.open_orders_for_symbol('')

    def open_orders_for_symbol(self, symbol: str) -> dict[str, Any]:
        rows = _rows(self._get('/fapi/v1/openOrders', {'symbol': symbol} if symbol else {}))
        return {'list': [_order(row) for row in rows + self._algos(symbol)]}

    def open_orders_for_symbols(self, symbols) -> dict[str, Any]:
        from .request_budget import binance_weight
        symbols=sorted(set(symbols))
        if not symbols:return {'list':[]}
        paths=('/fapi/v1/openOrders','/fapi/v1/openAlgoOrders')
        single=sum(binance_weight(path,{'symbol':symbols[0]}) for path in paths)
        bulk=sum(binance_weight(path,{}) for path in paths)
        rows=([row for symbol in symbols for row in self.open_orders_for_symbol(symbol)['list']]
              if len(symbols)*single<=bulk else self.open_orders()['list'])
        return {'list':[row for row in rows if row['symbol'] in symbols]}

    def order_history(self, symbol: str, order_link_id: str = '') -> dict[str, Any]:
        if order_link_id and all(self._memo_fresh(path, {'symbol': symbol, 'limit': 1000})
                                 for path in ('/fapi/v1/allOrders', '/fapi/v1/allAlgoOrders')):
            # one coin's pass checked each order with its own request (8-12 per coin).
            # When this coin's order history was just read in the pass (memo), it answers; otherwise ask directly.
            found = [row for row in self.order_history(symbol)['list'] if row.get('orderLinkId') == order_link_id]
            if len(found) == 1:
                return {'list': found}
        if order_link_id:
            try:
                return {'list': [_order(self._get('/fapi/v1/order', {'symbol': symbol, 'origClientOrderId': order_link_id}))]}
            except BinanceFuturesError as exc:
                if exc.ret_code == -2013:
                    return {'list': []}
                raise
        combined = []
        params: dict[str, Any] = {'symbol': symbol, 'limit': 1000}
        while True:
            page = _rows(self._get('/fapi/v1/allOrders', params))
            combined.extend(page)
            if len(page) < 1000:
                break
            next_id = max(int(row['orderId']) for row in page) + 1
            if params.get('orderId', -1) >= next_id:
                raise BinanceFuturesError('Binance did not advance the order history page.')
            params['orderId'] = next_id
        mapped = {str(row['orderId']): _order(row) for row in combined}
        params = {'symbol': symbol, 'limit': 1000}
        while True:
            page = _rows(self._get('/fapi/v1/allAlgoOrders', params))
            for algo in page:
                actual_id = str(algo.get('actualOrderId') or '')
                if not actual_id or actual_id == '0':
                    continue
                actual = mapped.get(actual_id)
                if actual is None:
                    actual = _order(self._get('/fapi/v1/order', {'symbol': symbol, 'orderId': actual_id}))
                    mapped[actual_id] = actual
                protection = _order(algo)
                actual['stopOrderType'] = protection['stopOrderType']
                # Preserve the execution's identity. Its client ID can differ
                # from the trigger's; actualOrderId is the exact exchange link.
                if (_owned_algo(algo) and protection['reduceOnly']
                        and algo.get('symbol') == actual.get('symbol')
                        and protection['side'] == actual.get('side')
                        and algo.get('positionSide') == 'BOTH'):
                    actual['protectionOrderLinkId'] = protection['orderLinkId']
                    actual['reduceOnly'] = True
                    actual['triggerPrice'] = protection['triggerPrice']
            if len(page) < 1000:
                break
            next_id = max(int(row['algoId']) for row in page) + 1
            if params.get('algoId', -1) >= next_id:
                raise BinanceFuturesError('Binance did not advance the protective orders page.')
            params['algoId'] = next_id
        return {'list': list(mapped.values())}

    def fee_rate(self, symbol: str) -> dict[str, Any]:
        row = self._get('/fapi/v1/commissionRate', {'symbol': symbol})
        maker, taker = _decimal(row['makerCommissionRate']), _decimal(row['takerCommissionRate'])
        return {'list': [{'symbol': symbol, 'makerFeeRate': str(maker),
                          'takerFeeRate': str(taker), 'baseMakerFee': str(maker),
                          'baseTakerFee': str(taker), 'planningFeeBasis': 'ACCOUNT_COMMISSION_RATE'}]}

    def fee_details(self, symbol: str, discount: dict[str, Any]) -> dict[str, Any]:
        fees = self.fee_rate(symbol)['list'][0]
        factor = _decimal('0.90') if discount['discountEligible'] else _decimal('1')
        return {**fees, **discount,
                'effectiveMakerFee': str(_decimal(fees['baseMakerFee']) * factor),
                'effectiveTakerFee': str(_decimal(fees['baseTakerFee']) * factor),
                'effectiveFeeConfirmed': False, 'effectiveFeeBasis': 'EXPECTED_BNB_DISCOUNT' if discount['discountEligible'] else 'STANDARD',
                'planningMakerFee': fees['makerFeeRate'], 'planningTakerFee': fees['takerFeeRate']}

    def _trades(self, symbol: str) -> list[dict[str, Any]]:
        # userTrades defaults to only seven days. Hydrate the documented three
        # calendar months in valid time windows, then fetch only the increment.
        # Cache identity hashes the key, never stores credentials in its index.
        now_ms = self._clock_ms() + self._offset_ms
        oldest_ms = _retention_start_ms(now_ms)
        cache_key = (self._base_url, hashlib.sha256(self._api_key.encode()).hexdigest(), symbol)
        with _TRADE_CACHE_LOCK:
            symbol_lock = _TRADE_SYMBOL_LOCKS.setdefault(cache_key, threading.RLock())
        with symbol_lock:
            previous_until, previous = _TRADE_CACHE.get(cache_key, (oldest_ms, {}))
            combined = {identity: row for identity, row in previous.items() if int(row['time']) >= oldest_ms}
            # Re-read a complete allowed seven-day window so delayed publication
            # is not skipped merely because a prior response ended at now.
            start = max(oldest_ms, min(previous_until, now_ms) - 7 * 24 * 60 * 60 * 1000 + 1)
            while start <= now_ms:
                end = min(now_ms, start + 7 * 24 * 60 * 60 * 1000 - 1)
                cursor = start
                while True:
                    page = _rows(self._get('/fapi/v1/userTrades', {
                        'symbol': symbol, 'limit': 1000, 'startTime': cursor, 'endTime': end,
                    }))
                    for row in page:
                        combined[int(row['id'])] = row
                    if len(page) < 1000:
                        break
                    next_time = max(int(row['time']) for row in page)
                    if next_time <= cursor:
                        raise BinanceFuturesError('Binance did not return a complete page of executions for one timestamp; PnL remains unconfirmed.')
                    cursor = next_time  # Inclusive boundary: deduplicate by fill ID.
                start = end + 1
            _TRADE_CACHE[cache_key] = (now_ms, combined)
            result = sorted(combined.values(), key=lambda row: (int(row['time']), int(row['id'])))
        if self._execution_sink:
            self._execution_sink(result)
        return result

    def liquidation_orders(self, symbol: str, *, start_ms: int) -> dict[str, Any]:
        """Exact LIQUIDATION-only force-order history; never infer from a loss."""
        end_ms = self._clock_ms() + self._offset_ms
        if type(start_ms) is not int or not 0 <= start_ms <= end_ms:
            raise BinanceFuturesError('Invalid liquidation history interval.')
        found = {}
        start = start_ms
        while start <= end_ms:
            end = min(end_ms, start + 7 * 24 * 60 * 60 * 1000 - 1)
            cursor = start
            while True:
                page = _rows(self._get('/fapi/v1/forceOrders', {
                    'symbol': symbol, 'autoCloseType': 'LIQUIDATION',
                    'startTime': cursor, 'endTime': end, 'limit': 100,
                }))
                for row in page:
                    mapped = _order(row)
                    mapped['liquidationType'] = 'LIQUIDATION'
                    identity = mapped['orderId']
                    if identity in found and found[identity] != mapped:
                        raise BinanceFuturesError('Conflicting Binance liquidation facts.')
                    found[identity] = mapped
                if len(page) < 100:
                    break
                next_time = max(int(row['time']) for row in page)
                if next_time <= cursor:
                    raise BinanceFuturesError('Binance liquidation history is incomplete.')
                cursor = next_time  # Inclusive boundary, deduplicated by exact ID.
            start = end + 1
        return {'list': list(found.values()), 'historyComplete': True}

    def execution_history(self, symbol: str = '') -> dict[str, Any]:
        if not symbol:
            return {'list': []}
        return {'list': [{**row, 'execId': str(row['id']), 'execQty': row['qty'],
                          'execPrice': row['price'], 'execTime': str(row['time']),
                          'isMaker': row['maker'], 'execFee': row['commission'],
                          'feeRate': str(_decimal(row['commission']) / _decimal(row['quoteQty'])) if row['commissionAsset'] == 'USDT' and _decimal(row['quoteQty']) > ZERO else None,
                          'feeUsdtConfirmed': row['commissionAsset'] == 'USDT'}
                         for row in self._trades(symbol)]}

    def execution_history_window(self, symbol: str, *, start_ms: int, end_ms: int) -> dict[str, Any]:
        if type(start_ms) is not int or type(end_ms) is not int or not 0 <= start_ms <= end_ms:
            raise BinanceFuturesError('Invalid Grid execution history interval.')
        now_ms = self._clock_ms()
        if start_ms < _retention_start_ms(now_ms) or end_ms > now_ms:
            raise BinanceFuturesError('Grid interval is outside the available Binance history.')
        # A cell/cycle proof needs this interval, never the account's entire
        # archive or its shared hydration lock. Saturated pages are split into
        # disjoint intervals so same-millisecond fills cannot be skipped.
        def read(lo, hi):
            rows = _rows(self._get('/fapi/v1/userTrades', {
                'symbol': symbol, 'startTime': lo, 'endTime': hi, 'limit': 1000,
            }))
            seen = set()
            for row in rows:
                identity = int(row['id'])
                if (row.get('symbol') != symbol or not lo <= int(row['time']) <= hi
                        or identity in seen):
                    raise BinanceFuturesError('Execution history does not match the requested window.')
                seen.add(identity)
            if len(rows) < 1000:
                return rows
            if lo == hi:
                raise BinanceFuturesError('Cannot confirm all executions within a single millisecond.')
            mid = (lo + hi) // 2
            return read(lo, mid) + read(mid + 1, hi)
        found = []
        start = start_ms
        while start <= end_ms:
            end = min(end_ms, start + 7 * 24 * 60 * 60 * 1000 - 1)
            found.extend(read(start, end))
            start = end + 1
        found.sort(key=lambda row: (int(row['time']), int(row['id'])))
        if self._execution_sink:
            self._execution_sink(found)
        return {'list': found,
                'historyComplete': True, 'historyFrom': start_ms, 'historyTo': end_ms}

    def funding_history_window(self, symbol: str, *, start_ms: int, end_ms: int) -> Decimal:
        """Signed native USDT funding for one symbol over a complete window."""
        now = self._clock_ms()
        if not _retention_start_ms(now) <= start_ms <= end_ms <= now:
            raise BinanceFuturesError('Funding interval is outside the available Binance history.')

        def read(lo, hi):
            rows = _rows(self._get('/fapi/v1/income', {
                'symbol': symbol, 'incomeType': 'FUNDING_FEE',
                'startTime': lo, 'endTime': hi, 'limit': 1000,
            }))
            if len(rows) >= 1000:
                if lo == hi:
                    raise BinanceFuturesError('Cannot confirm all Binance funding events.')
                mid = (lo + hi) // 2
                return read(lo, mid) + read(mid + 1, hi)
            for row in rows:
                if (row.get('symbol') != symbol or row.get('incomeType') != 'FUNDING_FEE'
                        or row.get('asset') != 'USDT' or not lo <= int(row['time']) <= hi
                        or row.get('tranId') in (None, '')):
                    raise BinanceFuturesError('Funding history does not match the requested window.')
            return rows

        amounts = {}
        start = start_ms
        while start <= end_ms:
            end = min(end_ms, start + 7 * 24 * 60 * 60 * 1000 - 1)
            for row in read(start, end):
                identity = str(row['tranId'])
                if identity in amounts:
                    raise BinanceFuturesError('Duplicate Binance funding event.')
                amounts[identity] = _decimal(row['income'])
            start = end + 1
        return sum(amounts.values(), ZERO)

    def closed_pnl_for_symbol(self, symbol: str) -> dict[str, Any]:
        before = _rows(self._get('/fapi/v3/positionRisk', {'symbol': symbol}))
        trades = self._trades(symbol)
        rows = _rows(self._get('/fapi/v3/positionRisk', {'symbol': symbol}))
        confirmed = self._trades(symbol)
        quantities = lambda values: sorted((row["positionSide"], row["positionAmt"], row["entryPrice"]) for row in values)
        if quantities(before) != quantities(rows) or trades != confirmed:
            raise BinanceFuturesError('Binance executions changed during PnL reconciliation. Rechecking.')
        current = next((row for row in rows if row.get('positionSide') == 'BOTH'), None)
        current_qty = _decimal(current['positionAmt']) if current else ZERO
        return {'list': realized_closes(trades, current_qty), 'historyScope': 'BINANCE_AVAILABLE_TRADE_HISTORY'}

    def closed_pnl(self, on_progress=None, on_partial=None, since_ms=None) -> dict[str, Any]:
        self._background_history = True  # Today and archive share the same read budget.
        # Income discovers symbols even after positions close; paginate, do not
        # infer history from only currently open positions.
        symbols: set[str] = set()
        recent_symbols = {}
        now_ms = self._clock_ms() + self._offset_ms
        flows = {'FUNDING_FEE': {}, 'INSURANCE_CLEAR': {}}
        # /income has no page parameter. Split saturated inclusive time windows;
        # do not repeatedly request the first 1000 rows or skip same-ms flows.
        def income_rows(lo,hi):
            rows=_rows(self._get('/fapi/v1/income',{'startTime':lo,'endTime':hi,'limit':1000}))
            if len(rows)>=1000:
                if lo>=hi or any(not lo<=int(row.get('time',-1))<=hi for row in rows):
                    raise BinanceFuturesError('Binance did not confirm the full income history window.')
                mid=(lo+hi)//2
                return income_rows(lo,mid)+income_rows(mid+1,hi)
            return rows
        rows=income_rows(since_ms if since_ms is not None else _retention_start_ms(now_ms),now_ms)
        for row in rows:
            if since_ms is not None:
                events = flows.get(row.get('incomeType'))
                if events is not None and row.get('asset') == 'USDT':
                    identity = str(row.get('tranId') or '')
                    if not identity or (identity in events and events[identity] != row):
                        events[None] = None
                    else:events[identity] = row
            if row.get('symbol','').endswith('USDT') and (since_ms is None or int(row.get('time') or 0)>=since_ms):
                symbols.add(row['symbol'])
                recent_symbols[row['symbol']]=max(recent_symbols.get(row['symbol'],0),int(row.get('time') or 0))
        combined = []
        if on_progress: on_progress(0, len(symbols))
        # Bound independent symbol reads; never truncate the accounting scope.
        self._background_history = True
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(self.closed_pnl_for_symbol, symbol) for symbol in sorted(symbols, key=lambda symbol: (-recent_symbols.get(symbol, 0), symbol))]
            for index, future in enumerate(as_completed(futures), 1):
                try:
                    verified_rows = future.result()['list']
                    if since_ms is not None:
                        verified_rows = [row for row in verified_rows if int(row['updatedTime']) >= since_ms]
                    combined.extend(verified_rows)
                    if on_partial: on_partial(verified_rows)
                except Exception:
                    for pending in futures: pending.cancel()
                    raise
                if on_progress: on_progress(index, len(symbols))
        result = {'list': combined, 'historyScope': 'BINANCE_AVAILABLE_TRADE_HISTORY'}
        if since_ms is not None:
            def flow_total(events):
                if None in events:
                    return None
                try:
                    amounts = [Decimal(str(event['income'])) for event in events.values()
                               if since_ms <= int(event['time']) <= now_ms]
                    if not all(amount.is_finite() for amount in amounts):
                        return None
                    return str(sum(amounts, ZERO))
                except (ArithmeticError, KeyError, TypeError, ValueError):
                    return None
            result['dailyCashFlows'] = {
                'fundingUsdt': flow_total(flows['FUNDING_FEE']),
                'liquidationUsdt': flow_total(flows['INSURANCE_CLEAR']),
                'asOfMs': now_ms,
            }
        return result

    def set_leverage(self, symbol: str, leverage: str) -> dict[str, Any]:
        self.account_info()
        value = _decimal(leverage)
        if value <= ZERO or value != value.to_integral_value():
            raise BinanceFuturesError('Binance requires a positive whole-number leverage.', rejected=True)
        return self._write('POST', '/fapi/v1/leverage', {'symbol': symbol, 'leverage': str(int(value))})

    def prepare_grid_symbol(self, symbol: str, leverage: str, *, notional: str) -> None:
        """User-requested Grid setup; no exposure until settings are read back."""
        self.account_info()
        value, planned = _decimal(leverage), _decimal(notional)
        if not value.is_finite() or value <= ZERO or value != value.to_integral_value():
            raise BinanceFuturesError('Binance requires a positive whole-number leverage.', rejected=True)
        if not planned.is_finite() or planned <= ZERO:
            raise BinanceFuturesError('Planned Grid notional is not confirmed.', rejected=True)
        rows = _rows(self._get('/fapi/v1/leverageBracket', {'symbol': symbol}))
        item = next((row for row in rows if row.get('symbol') == symbol), {})
        bracket = next((row for row in item.get('brackets', [])
                        if _decimal(row['notionalFloor']) <= planned < _decimal(row['notionalCap'])), None)
        if bracket is None or value > _decimal(bracket['initialLeverage']):
            raise BinanceFuturesError(f'{symbol}: size {notional} USDT and leverage {leverage} exceed the current Binance bracket.', rejected=True)
        try:
            self.set_margin_mode('ISOLATED_MARGIN', symbol=symbol)
        except BinanceFuturesError as exc:
            if exc.rejected:
                raise
            # An uncertain settings write is resolved by reads, never replayed.
        if self.symbol_margin_mode(symbol) != 'ISOLATED_MARGIN':
            raise BinanceFuturesError(f'{symbol}: Binance did not confirm Isolated.', rejected=True)
        try:
            result = self.set_leverage(symbol, leverage)
        except BinanceFuturesError as exc:
            if exc.rejected:
                raise
            result = {}
        configs = _rows(self._get('/fapi/v1/symbolConfig', {'symbol': symbol}))
        confirmed = next((row for row in configs if row.get('symbol') == symbol), {})
        if confirmed.get('marginType') != 'ISOLATED' or _decimal(confirmed.get('leverage', '0')) != value:
            raise BinanceFuturesError(f'{symbol}: Binance did not confirm Isolated and leverage {leverage}. Entry was not sent.', rejected=True)
        if result.get('maxNotionalValue') is not None and planned > _decimal(result['maxNotionalValue']):
            raise BinanceFuturesError(f'{symbol}: Grid notional exceeds the confirmed limit for the selected leverage.', rejected=True)

    def set_margin_mode(self, margin_mode: str, *, symbol: str) -> dict[str, Any]:
        self.account_info()
        if margin_mode != 'ISOLATED_MARGIN':
            raise BinanceFuturesError('This Binance configuration requires Isolated margin.', rejected=True)
        if self.symbol_margin_mode(symbol) == margin_mode:
            return {'marginMode': margin_mode}
        rows = _rows(self._get('/fapi/v3/positionRisk', {'symbol': symbol}))
        orders = self.open_orders_for_symbol(symbol)['list']
        if any(_decimal(row['positionAmt']) != ZERO for row in rows) or orders:
            raise BinanceFuturesError('Binance margin mode cannot be changed with an open position or open orders.', rejected=True)
        return self._write('POST', '/fapi/v1/marginType', {'symbol': symbol, 'marginType': 'ISOLATED'})

    def place_order(self, *, symbol: str, side: str, order_type: str, quantity: str,
                    order_link_id: str, price: str | None = None, time_in_force: str | None = None,
                    reduce_only: bool = False, take_profit: str | None = None,
                    stop_loss: str | None = None) -> dict[str, Any]:
        self.account_info()
        if not reduce_only and self.symbol_margin_mode(symbol) != 'ISOLATED_MARGIN':
            raise BinanceFuturesError('New Binance exposure requires Isolated margin for this pair.', rejected=True)
        # Binance cannot attach SL atomically to a regular order. Install the
        # close-only trigger first, verify it, then submit exposure. A rejected
        # entry leaves an inert close-only trigger for worker reconciliation.
        if take_profit or stop_loss:
            provisional_quantity = None
            positions = self.position(symbol)['list']
            if not any(_decimal(row['size']) > ZERO for row in positions):
                # Both Demo and Live reject flat closePosition (-4509).
                # Protect only the requested entry quantity until its fill;
                # the worker verifies close-all replacements before Grid cells.
                provisional_quantity = quantity
            self._set_protection(symbol, side, take_profit=take_profit, stop_loss=stop_loss,
                                 provisional_quantity=provisional_quantity)
        params: dict[str, Any] = {'symbol': symbol, 'side': side.upper(), 'type': order_type.upper(),
                                  'quantity': quantity, 'newClientOrderId': order_link_id,
                                  'positionSide': 'BOTH', 'reduceOnly': str(reduce_only).lower()}
        if price is not None:
            params['price'] = price
        if order_type.upper() == 'LIMIT':
            params['timeInForce'] = 'GTX' if time_in_force == 'PostOnly' else (time_in_force or 'GTC')
        row = self._write('POST', '/fapi/v1/order', params)
        return {'orderId': str(row['orderId']), 'orderLinkId': order_link_id}

    BATCH_LIMIT = 5  # Binance batchOrders allows at most 5

    def place_orders_batch(self, symbol: str, orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """grid cells go out in packs (Binance batchOrders, at most 5).
        Each item: side, quantity, price, order_link_id, reduce_only (Limit PostOnly).
        Returns one result per item in request order: {'orderId', 'orderLinkId'} or
        {'error', 'code', 'rejected'}. A lost/unclear response raises; the caller then
        checks every order of the pack by its own link id and never resends blindly."""
        if not 1 <= len(orders) <= 5:
            raise ValueError('Binance batch: 1 to 5 orders.')
        self.account_info()
        if any(not o['reduce_only'] for o in orders) and self.symbol_margin_mode(symbol) != 'ISOLATED_MARGIN':
            raise BinanceFuturesError('New Binance exposure requires Isolated margin for this pair.', rejected=True)
        payload = [{'symbol': symbol, 'side': o['side'].upper(), 'type': 'LIMIT', 'quantity': str(o['quantity']),
                    'price': str(o['price']), 'timeInForce': 'GTX', 'newClientOrderId': o['order_link_id'],
                    'positionSide': 'BOTH', 'reduceOnly': str(bool(o['reduce_only'])).lower()} for o in orders]
        rows = self._write('POST', '/fapi/v1/batchOrders', {'batchOrders': json.dumps(payload, separators=(',', ':'))})
        if not isinstance(rows, list) or len(rows) != len(orders):
            raise BinanceFuturesError('Binance returned an incomplete batch response; checking each order.', rejected=False)
        results = []
        for order, row in zip(orders, rows):
            if isinstance(row, dict) and row.get('orderId') is not None:
                if str(row.get('clientOrderId')) != order['order_link_id']:
                    raise BinanceFuturesError('Binance batch response did not match the orders; checking each one.', rejected=False)
                results.append({'orderId': str(row['orderId']), 'orderLinkId': order['order_link_id']})
            else:
                code = (row or {}).get('code') if isinstance(row, dict) else None
                results.append({'error': str((row or {}).get('msg') if isinstance(row, dict) else row), 'code': code,
                                # an explicit negative code is the exchange's refusal of this order
                                'rejected': isinstance(code, int) and code < 0 and code not in (-1006, -1007, -1003, -1015)})
        return results

    def place_grid_entry(self, **kwargs) -> dict[str, Any]:
        """A resting lower BUY cannot preinstall a TP below the current market.

        Keep selected SL native before exposure. Shared supervision installs TP
        once inventory appears and confirms full protection before Grid cells.
        """
        if kwargs.get('order_type') != 'Limit' or kwargs.get('time_in_force') != 'PostOnly':
            raise BinanceFuturesError('A deferred entry requires Limit PostOnly.', rejected=True)
        kwargs.pop('take_profit', None)
        return self.place_order(**kwargs)

    def cancel_order(self, symbol: str, *, order_id: str = '', order_link_id: str = '') -> dict[str, Any]:
        if order_id.startswith('algo:'):
            return self._write('DELETE', '/fapi/v1/algoOrder', {'algoId': order_id[5:]})
        params: dict[str, Any] = {'symbol': symbol}
        params.update({'orderId': order_id} if order_id else {'origClientOrderId': order_link_id})
        return self._write('DELETE', '/fapi/v1/order', params)

    def cancel_all_orders(self, symbol: str) -> dict[str, Any]:
        # Preserve protective algos: they are managed separately and must survive
        # cancellation of grid cells while an open position is retained.
        return self._write('DELETE', '/fapi/v1/allOpenOrders', {'symbol': symbol})

    def is_full_position_protection(self, row: dict[str, Any]) -> bool:
        """Native identity/semantics; shared caller verifies cycle and saved trigger."""
        kind = row.get('stopOrderType')
        prefix = {'TakeProfit': 'chtp', 'StopLoss': 'chsl'}.get(kind)
        return bool(prefix and _owned_algo(row)
                    and str(row.get('clientAlgoId', '')).startswith(prefix)
                    and str(row.get('orderId')) == 'algo:' + str(row.get('algoId'))
                    and row.get('orderType') == ('Take_Profit_Market' if kind == 'TakeProfit' else 'Stop_Market')
                    and row.get('positionSide') == 'BOTH'
                    and row.get('closePosition') is True
                    and row.get('workingType') == 'CONTRACT_PRICE')

    def clear_flat_protection(self, symbol: str) -> None:
        """Remove only CoinHelm's close-only triggers after confirmed flatness."""
        rows = _rows(self._get('/fapi/v3/positionRisk', {'symbol': symbol}))
        if any(_decimal(row['positionAmt']) != ZERO for row in rows):
            return
        regular = _rows(self._get('/fapi/v1/openOrders', {'symbol': symbol}))
        if any(row.get('reduceOnly') is not True for row in regular):
            return  # A still pending entry needs its preinstalled protection.
        for row in self._algos(symbol):
            if _owned_algo(row) and (row.get('closePosition') is True or row.get('reduceOnly') is True) and row.get('positionSide') == 'BOTH':
                self._write('DELETE', '/fapi/v1/algoOrder', {'algoId': row['algoId']})

    def amend_order(self, symbol: str, *, order_id: str, price: str) -> dict[str, Any]:
        try:
            current = self._get('/fapi/v1/order', {'symbol': symbol, 'orderId': order_id})
            side, quantity = current['side'], current['origQty']
            reduce_only = str(current.get('reduceOnly') is True).lower()
        except Exception as exc:
            # A failed read has no ambiguous trading outcome: PUT was never
            # called. Keep this distinct from a lost response to the write.
            error = BinanceFuturesError(f'Price change was not sent: {exc}',
                                        rejected=False, ret_code=getattr(exc, 'ret_code', None))
            error.not_sent = True
            raise error from exc
        return self._write('PUT', '/fapi/v1/order', {'symbol': symbol, 'orderId': order_id,
                 'side': side, 'quantity': quantity, 'price': price,
                 'reduceOnly': reduce_only})

    def _set_protection(self, symbol: str, entry_side: str, *, take_profit: Any = _UNSET,
                        stop_loss: Any = _UNSET, provisional_quantity: str | None = None) -> dict[str, Any]:
        self.account_info()
        old = self._algos(symbol)
        close_side = 'SELL' if entry_side == 'Buy' else 'BUY'
        for kind, value in [('STOP_MARKET', stop_loss), ('TAKE_PROFIT_MARKET', take_profit)]:
            if value is _UNSET:
                continue
            prefix = 'chsl' if kind == 'STOP_MARKET' else 'chtp'
            bridge_prefix = 'chbsl' if kind == 'STOP_MARKET' else 'chbtp'
            owned = [row for row in old if _owned_algo(row) and row.get('clientAlgoId', '').startswith((prefix, bridge_prefix)) and row.get('orderType') == kind and row.get('side') == close_side and (row.get('closePosition') is True or row.get('reduceOnly') is True) and row.get('positionSide') == 'BOTH']
            if value and _decimal(value) > ZERO:
                identity = f'{symbol}:{close_side}:{value}'
                if provisional_quantity is not None:
                    identity += f':reduce:{provisional_quantity}'
                link = prefix + hashlib.sha256(identity.encode()).hexdigest()[:28]
                existing = next((row for row in owned
                                 if row.get('clientAlgoId') == link
                                 or (_decimal(row.get('triggerPrice', '0')) == _decimal(value)
                                     and (row.get('closePosition') is True if provisional_quantity is None
                                          else row.get('closePosition') is False
                                          and row.get('reduceOnly') is True
                                          and _decimal(row.get('quantity', '0')) == _decimal(provisional_quantity)))), None)
                if existing is not None:
                    # Database numeric padding must not create a duplicate close-position trigger.
                    link = existing['clientAlgoId']
                if existing is None:
                    protection = ({'quantity': provisional_quantity, 'reduceOnly': 'true', 'timeInForce': 'GTC'}
                                  if provisional_quantity is not None else {'closePosition': 'true'})
                    params = {'algoType': 'CONDITIONAL', 'symbol': symbol,
                              'side': close_side, 'positionSide': 'BOTH', 'type': kind,
                              'triggerPrice': str(value), **protection,
                              'workingType': 'CONTRACT_PRICE', 'clientAlgoId': link}
                    try:
                        created = self._write('POST', '/fapi/v1/algoOrder', params)
                    except BinanceFuturesError as exc:
                        if exc.ret_code != -4130 or not exc.rejected or provisional_quantity is not None:
                            raise
                        from .binance_protection import replace_with_bridge
                        created, removed, bridge = replace_with_bridge(self,symbol,close_side,kind,params,owned,old)
                        owned = [r for r in owned if str(r['algoId'])!=str(removed)]
                        if not any(str(r['algoId'])==str(bridge['algoId']) for r in owned):owned.append(bridge)
                else:
                    created = existing
                # Binance can acknowledge an algo before its query index is
                # visible. Re-read the acknowledged identity; never repeat POST.
                params = {'algoId': created['algoId']} if created.get('algoId') else {'clientAlgoId': link}
                for attempt in range(5):
                    try:
                        with fresh_reads(self):
                            confirmed = self._get('/fapi/v1/algoOrder', params)
                        break
                    except BinanceFuturesError as exc:
                        if exc.ret_code != -2013 or attempt == 4:
                            raise
                        time.sleep(0.2)
                close_only = (confirmed.get('closePosition') is True if provisional_quantity is None
                              else confirmed.get('reduceOnly') is True
                              and confirmed.get('closePosition') is False
                              and _decimal(confirmed.get('quantity', '0')) == _decimal(provisional_quantity))
                if (confirmed.get('algoStatus') != 'NEW'
                        or confirmed.get('clientAlgoId') != link
                        or confirmed.get('symbol') != symbol or confirmed.get('side') != close_side
                        or confirmed.get('positionSide') != 'BOTH' or not close_only
                        or confirmed.get('orderType') != kind
                        or _decimal(confirmed.get('triggerPrice', '0')) != _decimal(value)):
                    raise BinanceFuturesError('Binance did not confirm the new protective order. The previously confirmed protection is kept.')
                for row in owned:
                    if row['clientAlgoId'] != link:
                        self._write('DELETE', '/fapi/v1/algoOrder', {'algoId': row['algoId']})
            else:
                for row in owned:
                    self._write('DELETE', '/fapi/v1/algoOrder', {'algoId': row['algoId']})
        return {}

    def set_trading_stop(self, symbol: str, *, take_profit: Any = _UNSET,
                         stop_loss: Any = _UNSET) -> dict[str, Any]:
        positions = self.position(symbol)['list']
        active = next((row for row in positions if _decimal(row['size']) > ZERO), None)
        if not active:
            raise BinanceFuturesError('No open Binance position to set TP/SL on.', rejected=True)
        return self._set_protection(symbol, active['side'], take_profit=take_profit, stop_loss=stop_loss)

    def add_margin(self, symbol: str, margin: str) -> dict[str, Any]:
        return self.modify_position_margin(symbol, margin, reduce=False)

    def reduce_margin(self, symbol: str, margin: str) -> dict[str, Any]:
        return self.modify_position_margin(symbol, margin, reduce=True)

    def position_margin_history_window(self, symbol: str, *, start_ms: int, end_ms: int) -> dict[str, Any]:
        """Complete disjoint windows: identical same-ms rows must not be deduplicated."""
        if type(start_ms) is not int or type(end_ms) is not int or not 0 < start_ms <= end_ms:
            raise BinanceFuturesError('Invalid margin history interval.')
        calls = 0
        def read(lo, hi):
            nonlocal calls
            calls += 1
            if calls > 80:
                raise BinanceFuturesError('The full margin history requires a separate check.')
            rows = _rows(self._get('/fapi/v1/positionMargin/history', {
                'symbol': symbol, 'startTime': lo, 'endTime': hi, 'limit': 500,
            }))
            for row in rows:
                if row.get('symbol') != symbol or row.get('asset') != 'USDT' or not lo <= int(row['time']) <= hi:
                    raise BinanceFuturesError('Margin history does not match the requested window.')
            if len(rows) < 500:
                return rows
            if lo == hi:
                raise BinanceFuturesError('Cannot confirm all margin changes within a single millisecond.')
            mid = (lo + hi) // 2
            return read(lo, mid) + read(mid + 1, hi)
        return {'list': read(start_ms, end_ms), 'historyComplete': True,
                'historyFrom': start_ms, 'historyTo': end_ms}

    def position_margin_additions(self, symbol: str, start_time_ms: int) -> dict[str, Any]:
        """Return exchange-confirmed user additions since this Grid cycle began.

        Binance mixes trade-driven isolated-wallet changes and explicit user
        adjustments. Read complete disjoint windows before selecting positive
        type=1 USER_ADJUST rows; trade changes and withdrawals are not additions.
        """
        if start_time_ms <= 0:
            raise BinanceFuturesError('Invalid cycle start for margin history.')
        rows = self.position_margin_history_window(
            symbol, start_ms=start_time_ms, end_ms=self._clock_ms() + self._offset_ms,
        )['list']
        total = ZERO
        count = 0
        for row in rows:
            if row.get('deltaType') != 'USER_ADJUST' or int(row.get('type', 0)) != 1:
                continue
            if row.get('symbol') != symbol or row.get('asset') != 'USDT':
                raise BinanceFuturesError('Binance returned an ambiguous margin top-up history.')
            amount = _decimal(row.get('amount'))
            if amount <= ZERO or int(row.get('time', 0)) < start_time_ms:
                raise BinanceFuturesError('Binance returned an invalid margin top-up.')
            total += amount
            count += 1
        return {'asset': 'USDT', 'amount': str(total), 'count': count}

    def modify_position_margin(self, symbol: str, margin: str, *, reduce: bool) -> dict[str, Any]:
        self.account_info()
        if _decimal(margin) <= ZERO:
            raise BinanceFuturesError('The margin change amount must be positive.', rejected=True)
        if self.symbol_margin_mode(symbol) != 'ISOLATED_MARGIN':
            raise BinanceFuturesError('Adding margin is available only for an Isolated Binance position.', rejected=True)
        return self._write('POST', '/fapi/v1/positionMargin', {'symbol': symbol, 'positionSide': 'BOTH', 'amount': margin, 'type': 2 if reduce else 1})


def realized_closes(trades: list[dict[str, Any]], current_quantity: Decimal) -> list[dict[str, Any]]:
    """Allocate paid entry commission pro-rata, preserving its exact asset.

    Start quantity is reconstructed from the current exchange position and all
    returned fills. Missing starting fee basis or non-USDT commission keeps the
    USDT net pending, but the exact close, gross realised PnL, and paid fee asset
    remain visible. No currency conversion or zero fee is invented.
    """
    fills = sorted(trades, key=lambda row: (int(row['time']), int(row['id'])))
    if any(row.get('positionSide') != 'BOTH' for row in fills):
        return []
    signed = lambda row: _decimal(row['qty']) * (1 if row['side'] == 'BUY' else -1)
    position = current_quantity - sum((signed(row) for row in fills), ZERO)
    fee_basis: dict[str, Decimal] | None = {} if position == ZERO else None
    entry_value: Decimal | None = ZERO if position == ZERO else None
    closes: dict[str, dict[str, Any]] = {}
    for row in fills:
        delta, price = signed(row), _decimal(row['price'])
        qty = abs(delta)
        commission = _decimal(row['commission'])
        commission_asset = str(row.get('commissionAsset') or '').upper()
        if not commission_asset:
            raise BinanceFuturesError('Binance did not specify the actual fee currency.')
        closing = min(abs(position), qty) if position * delta < ZERO else ZERO
        if closing:
            order_id = str(row['orderId'])
            item = closes.setdefault(order_id, {'orderId': order_id, 'symbol': row['symbol'],
                'side': 'Buy' if row['side'] == 'BUY' else 'Sell', 'qty': ZERO,
                'grossPnlUsdt': ZERO, 'exitValue': ZERO, 'entryValue': ZERO,
                'entryValueConfirmed': True, 'feeBasisConfirmed': True,
                'fees': {}, 'updatedTime': str(row['time'])})
            item['qty'] += closing
            item['grossPnlUsdt'] += _decimal(row['realizedPnl'])
            item['exitValue'] += price * closing
            if entry_value is None:
                item['entryValueConfirmed'] = False
            else:
                item['entryValue'] += (entry_value / abs(position)) * closing
            if fee_basis is None:
                item['feeBasisConfirmed'] = False
            else:
                for asset, amount in fee_basis.items():
                    item['fees'][asset] = item['fees'].get(asset, ZERO) + amount * closing / abs(position)
            item['fees'][commission_asset] = item['fees'].get(commission_asset, ZERO) + commission * closing / qty
            item['updatedTime'] = str(row['time'])
            ratio = (abs(position) - closing) / abs(position)
            if fee_basis is not None:
                fee_basis = {asset: amount * ratio for asset, amount in fee_basis.items()}
            if entry_value is not None:
                entry_value *= ratio
        opening = qty - closing
        position += delta
        if closing and position == ZERO:
            fee_basis, entry_value = {}, ZERO
        if opening:
            if closing:  # A reversal starts a new position at the exact fill.
                fee_basis, entry_value = {}, ZERO
            if fee_basis is not None:
                fee_basis[commission_asset] = fee_basis.get(commission_asset, ZERO) + commission * opening / qty
            entry_value = None if entry_value is None else entry_value + price * opening
    results = []
    for item in closes.values():
        fees = item.pop('fees')
        fee_basis_confirmed = item.pop('feeBasisConfirmed')
        entry_value_confirmed = item.pop('entryValueConfirmed')
        net_confirmed = fee_basis_confirmed and set(fees).issubset({'USDT'})
        total_usdt_fee = fees.get('USDT', ZERO)
        results.append({
            **item,
            'qty': str(item['qty']),
            'grossPnlUsdt': str(item['grossPnlUsdt']),
            'closedPnl': str(item['grossPnlUsdt'] - total_usdt_fee) if net_confirmed else None,
            'pnlStatus': 'NET_CONFIRMED' if net_confirmed else 'NET_UNCONFIRMED',
            'feeByAsset': {asset: str(amount) for asset, amount in sorted(fees.items())},
            'avgEntryPrice': str(item['entryValue'] / item['qty']) if entry_value_confirmed else '',
            'avgExitPrice': str(item['exitValue'] / item['qty']),
        })
    return results


def instrument_blockers(instrument: dict[str, Any], *, leverage: Decimal,
                        notional: Decimal, quantity: Decimal, market: bool) -> list[str]:
    """Use actual Binance brackets and quantity filters; no synthetic limits."""
    if instrument.get('exchange') != 'BINANCE':
        return []
    blockers = []
    if leverage % 1 != ZERO:
        blockers.append('Binance accepts only whole-number leverage for this pair.')
    bracket = next((row for row in instrument.get('leverageBrackets', [])
                    if _decimal(row['notionalFloor']) <= notional < _decimal(row['notionalCap'])), None)
    if bracket is None or leverage > _decimal(bracket['initialLeverage']):
        blockers.append('Size and leverage exceed the confirmed Binance limit for this pair.')
    lot = instrument['marketLotSizeFilter'] if market else {
        'stepSize': instrument['lotSizeFilter']['qtyStep'],
        'minQty': instrument['lotSizeFilter']['minOrderQty'],
        'maxQty': instrument['lotSizeFilter']['maxOrderQty'],
    }
    step = _decimal(lot['stepSize'])
    if (quantity < _decimal(lot['minQty']) or quantity > _decimal(lot['maxQty'])
            or step <= ZERO or quantity % step != ZERO):
        blockers.append('Quantity does not match the Binance step or limit for this order type.')
    return blockers
