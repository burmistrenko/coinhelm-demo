"""Account-scoped display settings and exchange-confirmed Market suggestions."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from .auth import CurrentUser
from .config import ConfigurationError
from .exchange.interface import adapter_type
from .exchange.bybit import BybitMarketClient, BybitError
from .exchange.binance_futures import BinanceMarketClient, BinanceFuturesError

router = APIRouter()


class MarketSettings(BaseModel):
    symbols: list[str] = Field(max_length=12)
    period: Literal['5m', '15m', '1h', '4h', '24h', '7d', '30d', '90d', '180d']
    chartView: Literal['comparison', 'candles']
    candleSymbol: str


class MarketSymbol(BaseModel):
    symbol: str = Field(pattern=r'^[A-Z0-9]{1,26}USDT$')


def account_for(request, user):
    from .api import _scoped_profiles
    account = _scoped_profiles(request).exchange_connection(str(user['id']))
    if not account:
        raise HTTPException(status_code=404, detail='Trading account not found.')
    return account


def confirm_symbol(client, symbol):
    rows = client.historical_contracts((symbol,))
    if not any(row.get('symbol') == symbol and row.get('trading') is True
               and row.get('usdt_perpetual') is True for row in rows):
        raise HTTPException(status_code=422, detail=f'{symbol}: No valid USDT perpetual contract found on the selected exchange.')


@router.get('/market/workspace')
def get_workspace(request: Request, user: CurrentUser):
    account = account_for(request, user)
    with request.app.state.database.connect() as db:
        params = (user['id'], account['id'])
        row = db.execute('SELECT settings FROM market_workspaces WHERE user_id=%s AND exchange_connection_id=%s', params).fetchone()
        symbols = db.execute('SELECT symbol FROM market_workspace_symbols WHERE user_id=%s AND exchange_connection_id=%s ORDER BY symbol', params).fetchall()
    return {'settings': row['settings'] if row else None, 'options': [row['symbol'] for row in symbols]}


@router.put('/market/workspace')
def save_workspace(payload: MarketSettings, request: Request, user: CurrentUser):
    account = account_for(request, user)
    import re
    if any(not re.fullmatch(r'[A-Z0-9]{1,26}USDT', symbol) for symbol in payload.symbols):
        raise HTTPException(status_code=422, detail='Incorrect ticker.')
    if payload.candleSymbol and payload.candleSymbol not in payload.symbols:
        raise HTTPException(status_code=422, detail='The coin for the candles must be selected from the list.')
    settings = payload.model_dump()
    with request.app.state.database.connect() as db:
        db.execute('''INSERT INTO market_workspaces(user_id,exchange_connection_id,settings) VALUES(%s,%s,%s)
            ON CONFLICT(user_id,exchange_connection_id) DO UPDATE SET settings=EXCLUDED.settings''',
            (user['id'], account['id'], Jsonb(settings)))
    return {'settings': settings}


@router.post('/market/workspace/symbols')
def add_symbol(payload: MarketSymbol, request: Request, user: CurrentUser):
    account = account_for(request, user)
    config = request.app.state.config.exchange
    try:
        with adapter_type(account['exchange'], bybit=BybitMarketClient, binance=BinanceMarketClient)(
            base_url=config.base_url_for(account['exchange'], account['trading_mode']),
            timeout_seconds=config.request_timeout_seconds,
        ) as client:
            confirm_symbol(client, payload.symbol)
    except (BybitError, BinanceFuturesError, ConfigurationError) as exc:
        raise HTTPException(status_code=502, detail='The exchange has not confirmed the coin. Check again later.') from exc
    with request.app.state.database.connect() as db:
        db.execute('''INSERT INTO market_workspace_symbols(user_id,exchange_connection_id,symbol) VALUES(%s,%s,%s)
            ON CONFLICT DO NOTHING''', (user['id'], account['id'], payload.symbol))
    return {'symbol': payload.symbol}
