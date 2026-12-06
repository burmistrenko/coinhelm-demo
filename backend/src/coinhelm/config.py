from __future__ import annotations

import base64
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .demo import DemoConfig, load_demo_config


class ConfigurationError(RuntimeError):
    pass


@dataclass(frozen=True)
class DatabaseConfig:
    host: str
    port: int
    name: str
    user: str
    password: str

    @property
    def connection_kwargs(self) -> dict[str, object]:
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.name,
            "user": self.user,
            "password": self.password,
        }


@dataclass(frozen=True)
class SecurityConfig:
    auth_signing_key: bytes
    credential_encryption_key: bytes
    access_token_minutes: int
    refresh_token_days: int
    refresh_cookie_secure: bool
    login_failure_limit: int
    login_window_minutes: int


@dataclass(frozen=True)
class HttpConfig:
    host: str
    port: int
    cors_origins: tuple[str, ...]


@dataclass(frozen=True)
class ExchangeRuntimeConfig:
    request_timeout_seconds: float
    recv_window_ms: int
    bybit_demo_base_url: str
    bybit_live_base_url: str
    bybit_demo_private_ws_url: str
    bybit_live_private_ws_url: str

    binance_live_base_url: str = "https://fapi.binance.com"
    binance_demo_base_url: str = "https://demo-fapi.binance.com"
    binance_wallet_base_url: str = "https://api.binance.com"

    def binance_base_url_for(self, trading_mode: str) -> str:
        if trading_mode not in {"DEMO", "LIVE"}:
            raise ConfigurationError("Unsupported Binance trading mode")
        return self.binance_demo_base_url if trading_mode == "DEMO" else self.binance_live_base_url

    def base_url_for(self, exchange: str, trading_mode: str) -> str:
        if exchange == "BINANCE":
            return self.binance_base_url_for(trading_mode)
        if exchange != "BYBIT":
            raise ConfigurationError(f"Unsupported exchange: {exchange}")
        return self.bybit_demo_base_url if trading_mode == "DEMO" else self.bybit_live_base_url

    def private_ws_url_for(self, exchange: str, trading_mode: str) -> str:
        if exchange == 'BINANCE':
            if trading_mode not in {'DEMO', 'LIVE'}:
                raise ConfigurationError('Unsupported Binance trading mode')
            return 'wss://demo-fstream.binance.com/private' if trading_mode == 'DEMO' else 'wss://fstream.binance.com/private'
        if exchange != "BYBIT":
            raise ConfigurationError(f"No private stream configured for exchange: {exchange}")
        return (
            self.bybit_demo_private_ws_url
            if trading_mode == "DEMO"
            else self.bybit_live_private_ws_url
        )


@dataclass(frozen=True)
class OpportunityDownloadConfig:
    seconds_between_requests: float = 1.0
    weight_per_minute: int = 300
    shared_budget_fraction: float = 0.5


@dataclass(frozen=True)
class AppConfig:
    database: DatabaseConfig
    security: SecurityConfig
    http: HttpConfig
    exchange: ExchangeRuntimeConfig
    opportunities: OpportunityDownloadConfig = field(default_factory=OpportunityDownloadConfig)
    demo: DemoConfig = field(default_factory=DemoConfig)


def _required_text(section: dict, key: str) -> str:
    value = str(section.get(key) or "").strip()
    if not value:
        raise ConfigurationError(f"Missing required configuration value: {key}")
    return value


def _required_https_url(section: dict, key: str) -> str:
    value = _required_text(section, key).rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ConfigurationError(f"Configuration value {key} must be an HTTPS URL without credentials")
    if parsed.query or parsed.fragment:
        raise ConfigurationError(f"Configuration value {key} must not include a query or fragment")
    return value


def _required_wss_url(section: dict, key: str) -> str:
    value = _required_text(section, key).rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme != "wss" or not parsed.netloc or parsed.username or parsed.password:
        raise ConfigurationError(f"Configuration value {key} must be a WSS URL without credentials")
    if parsed.query or parsed.fragment:
        raise ConfigurationError(f"Configuration value {key} must not include a query or fragment")
    return value


def _secret_file(section: dict, key: str, *, min_bytes: int) -> bytes:
    path = Path(_required_text(section, key)).expanduser()
    try:
        raw = path.read_bytes().strip()
    except OSError as exc:
        raise ConfigurationError(f"Cannot read secret file for {key}: {path}") from exc
    if len(raw) < min_bytes:
        raise ConfigurationError(f"Secret file for {key} must contain at least {min_bytes} bytes")
    return raw


def _demo(section: dict | None) -> DemoConfig:
    try:
        return load_demo_config(section)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigurationError(f"Cannot read configuration file: {config_path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"Invalid TOML configuration: {config_path}") from exc

    database = raw.get("database") or {}
    security = raw.get("security") or {}
    http = raw.get("http") or {}
    exchange = raw.get("exchange") or {}
    refresh_cookie_secure = security.get("refresh_cookie_secure", True)
    if not isinstance(refresh_cookie_secure, bool):
        raise ConfigurationError("Configuration value refresh_cookie_secure must be a boolean")

    password = _secret_file(database, "password_file", min_bytes=12).decode("utf-8")
    auth_key = _secret_file(security, "auth_signing_key_file", min_bytes=32)
    encryption_key = _secret_file(
        security,
        "credential_encryption_key_file",
        min_bytes=32,
    )
    try:
        decoded_key = base64.urlsafe_b64decode(encryption_key)
    except Exception as exc:
        raise ConfigurationError("credential_encryption_key must be URL-safe base64") from exc
    if len(decoded_key) != 32:
        raise ConfigurationError("credential_encryption_key must decode to exactly 32 bytes")

    origins = tuple(str(value).rstrip("/") for value in http.get("cors_origins", []) if str(value).strip())
    return AppConfig(
        database=DatabaseConfig(
            host=_required_text(database, "host"),
            port=int(database.get("port")),
            name=_required_text(database, "name"),
            user=_required_text(database, "user"),
            password=password,
        ),
        security=SecurityConfig(
            auth_signing_key=auth_key,
            credential_encryption_key=encryption_key,
            access_token_minutes=int(security.get("access_token_minutes")),
            refresh_token_days=int(security.get("refresh_token_days")),
            refresh_cookie_secure=refresh_cookie_secure,
            login_failure_limit=int(security.get("login_failure_limit")),
            login_window_minutes=int(security.get("login_window_minutes")),
        ),
        http=HttpConfig(
            host=_required_text(http, "host"),
            port=int(http.get("port")),
            cors_origins=origins,
        ),
        opportunities=OpportunityDownloadConfig(**(raw.get("opportunity_download") or {})),
        demo=_demo(raw.get("demo")),
        exchange=ExchangeRuntimeConfig(
            request_timeout_seconds=float(exchange.get("request_timeout_seconds")),
            recv_window_ms=int(exchange.get("recv_window_ms")),
            bybit_demo_base_url=_required_https_url(exchange, "bybit_demo_base_url"),
            bybit_live_base_url=_required_https_url(exchange, "bybit_live_base_url"),
            bybit_demo_private_ws_url=_required_wss_url(
                exchange, "bybit_demo_private_ws_url",
            ),
            bybit_live_private_ws_url=_required_wss_url(
                exchange, "bybit_live_private_ws_url",
            ),
            binance_live_base_url=_required_https_url(
                {"binance_live_base_url": exchange.get("binance_live_base_url", "https://fapi.binance.com")}, "binance_live_base_url",
            ),
            binance_demo_base_url=_required_https_url(
                {"binance_demo_base_url": exchange.get("binance_demo_base_url", "https://demo-fapi.binance.com")}, "binance_demo_base_url",
            ),
            binance_wallet_base_url=_required_https_url(
                {"binance_wallet_base_url": exchange.get("binance_wallet_base_url", "https://api.binance.com")}, "binance_wallet_base_url",
            ),
        ),
    )
