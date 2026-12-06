"""Read-only Binance USDT-M connection verification. No order or transfer API."""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any, Callable
from urllib.parse import urlencode

import httpx

from .request_budget import budget_for
from .bybit import BybitError


class BinanceError(BybitError):
    """Safe error text: never includes a signed URL, credentials, or raw body."""


class BinanceConnectionClient:
    def __init__(
        self, *, base_url: str, wallet_base_url: str, api_key: str, api_secret: str,
        timeout_seconds: float, recv_window_ms: int,
        client: httpx.Client | None = None, clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip('/')
        self._wallet_base_url = wallet_base_url.rstrip('/')
        self._api_key = api_key
        self._api_secret = api_secret
        self._recv_window_ms = recv_window_ms
        self._client = client or httpx.Client(timeout=timeout_seconds, follow_redirects=False)
        self._owns_client = client is None
        self._request_budget = budget_for(self._owns_client)
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._offsets: dict[str, int] = {}

    def __enter__(self) -> BinanceConnectionClient:
        return self

    def __exit__(self, *_: object) -> None:
        if self._owns_client:
            self._client.close()

    def account(self) -> dict[str, Any]:
        return self._get(self._base_url, '/fapi/v3/account')

    def account_config(self) -> dict[str, Any]:
        return self._get(self._base_url, '/fapi/v1/accountConfig')

    def key_permissions(self) -> dict[str, Any]:
        return self._get(self._wallet_base_url, '/sapi/v1/account/apiRestrictions')

    def _before_request(self, path):
        try: self._request_budget.before("BINANCE", "GET", path)
        except BybitError as exc:
            raise BinanceError(str(exc), retry_after_seconds=exc.retry_after_seconds) from None

    def _sync_clock(self, origin: str) -> None:
        path = '/fapi/v1/time' if origin == self._base_url else '/api/v3/time'
        before = self._clock_ms()
        try:
            self._before_request(path)
            response = self._client.get(origin + path)
            self._request_budget.observe("BINANCE", "GET", path, response)
            data = response.json()
            if not response.is_success or not isinstance(data, dict) or type(data.get('serverTime')) is not int:
                raise BinanceError('Binance did not confirm server time. Retry the check later.')
            self._offsets[origin] = data['serverTime'] - (before + self._clock_ms()) // 2
        except (httpx.HTTPError, ValueError) as exc:
            raise BinanceError('Could not synchronize time with Binance. Retry the check later.') from exc

    def _get(self, origin: str, path: str) -> dict[str, Any]:
        for attempt in range(2):
            self._before_request(path)
            query = urlencode({'timestamp': self._clock_ms() + self._offsets.get(origin, 0),
                               'recvWindow': self._recv_window_ms})
            signature = hmac.new(self._api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
            try:
                response = self._client.get(
                    f'{origin}{path}?{query}&signature={signature}',
                    headers={'X-MBX-APIKEY': self._api_key},
                )
                self._request_budget.observe('BINANCE', 'GET', path, response)
            except httpx.TransportError as exc:
                if attempt == 0:
                    continue
                raise BinanceError('Could not reach Binance. Retry the connection check.') from exc
            if response.status_code >= 500:
                if attempt == 0:
                    continue
                raise BinanceError('Binance is temporarily unavailable. Retry the check later.')
            if response.status_code == 451:
                raise BinanceError('Binance is unavailable from the server\'s region.')
            if response.status_code in (418, 429):
                raise BinanceError('Binance rate-limited requests. Retry the check later.')
            if response.status_code in (401, 403):
                raise BinanceError('Binance rejected the API key: check the key, Futures permissions, IP list and Demo/Live mode.')
            try:
                data = response.json()
            except ValueError as exc:
                raise BinanceError('Binance returned an invalid response. Retry the check later.') from exc
            if not isinstance(data, dict):
                raise BinanceError('Binance returned an invalid response. Retry the check later.')
            code = data.get('code')
            if code == -1021 and attempt == 0:
                self._sync_clock(origin)
                continue
            if code == -1022:
                raise BinanceError('Invalid Binance signature. A system HMAC API key with the correct Secret Key is required.')
            if code == -1021:
                raise BinanceError('Binance rejected the request time even after synchronization. Retry the check later.')
            if code in (-2014, -2015):
                raise BinanceError('Binance rejected the API key: check the key, Futures permissions, IP list and Demo/Live mode.')
            if not response.is_success or (isinstance(code, int) and code < 0):
                raise BinanceError('Binance did not confirm account access. Check the key and USDT-M Futures permissions.')
            return data
        raise BinanceError('Binance is temporarily unavailable. Retry the check later.')


def validate_binance_connection(
    account: dict[str, Any], config: dict[str, Any], permissions: dict[str, Any] | None,
) -> None:
    assets = account.get('assets')
    if not isinstance(assets, list) or not any(isinstance(row, dict) and row.get('asset') == 'USDT' for row in assets):
        raise ValueError('Binance did not confirm the Futures USDT wallet. Check that USDT-M Futures is activated.')
    if config.get('canTrade') is not True:
        raise ValueError('Binance did not confirm trading is possible on the Futures account.')
    if permissions is not None:
        if permissions.get('enableReading') is not True or permissions.get('enableFutures') is not True:
            raise ValueError('Binance Live requires the Enable Reading and Enable Futures permissions.')
        if permissions.get('enableWithdrawals') is not False:
            raise ValueError('A Binance Live key must have the withdrawal permission disabled.')
        forbidden = {
            'enableSpotAndMarginTrading': 'Enable Spot & Margin Trading',
            'enableMargin': 'Margin',
            'enableInternalTransfer': 'Internal Transfer',
            'permitsUniversalTransfer': 'Universal Transfer',
            'enableVanillaOptions': 'Options',
        }
        enabled = [label for flag, label in forbidden.items() if permissions.get(flag) is True]
        if enabled:
            raise ValueError(f'Disable unnecessary Binance Futures key permissions ({", ".join(enabled)}).')
