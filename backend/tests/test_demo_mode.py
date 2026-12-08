"""Read-only demo mode: configuration, request guard and public info."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from coinhelm.demo import (
    READ_ONLY_CODE, READ_ONLY_MESSAGE, DemoConfig, DemoReadOnlyMiddleware, is_allowed, load_demo_config,
)


def _client() -> TestClient:
    app = FastAPI()

    @app.get("/api/grid/multi")
    def read():
        return {"ok": True}

    @app.post("/api/grid/multi/start")
    def write():
        return {"started": True}

    @app.post("/api/auth/login")
    def login():
        return {"accessToken": "t"}

    app.add_middleware(DemoReadOnlyMiddleware)
    return TestClient(app)


def test_disabled_by_default():
    assert load_demo_config(None) == DemoConfig()
    assert DemoConfig().public_info() == {"enabled": False}


def test_enabled_requires_guest_credentials():
    with pytest.raises(ValueError):
        load_demo_config({"enabled": True, "guest_email": "demo@coinhelm.app"})


def test_public_info_exposes_only_guest_sign_in():
    from coinhelm.demo import clear_account_snapshot

    clear_account_snapshot()
    config = load_demo_config({"enabled": True, "guest_email": " Demo@CoinHelm.app ",
                               "guest_password": "guest-pass", "snapshot_label": "2026-12-06"})
    assert config.public_info() == {"enabled": True, "guestEmail": "demo@coinhelm.app",
                                    "guestPassword": "guest-pass", "snapshot": "2026-12-06", "snapshotAt": None}


@pytest.mark.parametrize("method,path,allowed", [
    ("GET", "/api/grid/multi", True), ("HEAD", "/api/grid/multi", True), ("OPTIONS", "/api/x", True),
    ("POST", "/api/auth/login", True), ("POST", "/api/auth/refresh", True), ("POST", "/api/auth/logout", True),
    ("POST", "/api/auth/session", True), ("POST", "/api/auth/change-password", False),
    ("POST", "/api/grid/multi/start", False), ("PUT", "/api/market/workspace", False),
    ("DELETE", "/api/profile/module-accounts/GRID", False),
])
def test_guard_rules(method, path, allowed):
    assert is_allowed(method, path) is allowed


def test_middleware_refuses_writes_and_passes_reads_and_login():
    client = _client()
    assert client.get("/api/grid/multi").json() == {"ok": True}
    assert client.post("/api/auth/login").json() == {"accessToken": "t"}
    refused = client.post("/api/grid/multi/start")
    assert refused.status_code == 405
    assert refused.json() == {"detail": READ_ONLY_MESSAGE, "code": READ_ONLY_CODE}


# --- placeholder account data -------------------------------------------------

from pathlib import Path

from coinhelm.demo import account_snapshot, clear_account_snapshot, load_account_snapshot

SNAPSHOT = Path(__file__).resolve().parents[2] / "deploy" / "demo" / "account_snapshot.json"


@pytest.fixture
def snapshot():
    assert load_account_snapshot(SNAPSHOT)
    yield
    clear_account_snapshot()


def test_no_placeholder_data_unless_loaded():
    clear_account_snapshot()
    assert account_snapshot("BYBIT", "summary") is None
    assert load_account_snapshot(SNAPSHOT.with_name("missing.json")) is False


@pytest.mark.parametrize("exchange", ["BYBIT", "BINANCE"])
def test_placeholder_sections_match_dashboard_shapes(snapshot, exchange):
    summary = account_snapshot(exchange, "summary")
    account = summary["account"]
    assert summary["asOf"] and account["asset"] == "USDT"
    for key in ("equity", "walletBalance", "unrealisedPnl", "availableUsdt", "availableUsdtBasis", "inWorkUsdt"):
        assert account[key], key
    # A Neutral Grid starts flat, so an account may have open orders and no position yet.
    positions = account_snapshot(exchange, "positions")
    assert {order["symbol"] for order in positions["openOrders"]} <= {
        position["symbol"] for position in positions["positions"]}
    orders = account_snapshot(exchange, "open-orders")["openOrders"]
    assert orders and all(order["orderId"] and order["status"] for order in orders)
    assert account_snapshot(exchange, "closed-trades") is None


def test_placeholder_sections_are_copies(snapshot):
    account_snapshot("BYBIT", "summary")["account"]["equity"] = "0"
    assert account_snapshot("BYBIT", "summary")["account"]["equity"] != "0"


def test_dashboard_uses_placeholder_data_without_keys(snapshot):
    from coinhelm.dashboard import DashboardService

    service = DashboardService.__new__(DashboardService)
    row = {"id": "acc", "title": "Binance Demo", "exchange": "BINANCE", "trading_mode": "DEMO"}
    service._profiles = type("Profiles", (), {"exchange_connection": lambda self, user, account: row})()
    annotated = []
    service._annotate = lambda user, account, result, include_closed_order_ids: annotated.append(sorted(result))
    result = service.load_section("user", "acc", "positions")
    assert result["exchangeAccount"]["title"] == "Binance Demo"
    assert result["positions"] and "openOrders" not in result
    assert annotated and "openOrders" in annotated[0]


def test_connection_placeholders(snapshot):
    from coinhelm.demo import snapshot_value

    for exchange in ("BYBIT", "BINANCE"):
        masks = snapshot_value(exchange, "connection")
        assert masks["apiKeyMasked"] and masks["apiSecretMasked"]
    check = snapshot_value("BINANCE", "binancePreflight")
    assert check["api"] == "OK" and check["warnings"] == [] and check["fees"]
    assert snapshot_value("BYBIT", "binancePreflight") is None


def test_public_info_reports_when_the_placeholder_data_was_captured(snapshot):
    from coinhelm.demo import snapshot_time

    info = DemoConfig(enabled=True, guest_email="demo@coinhelm.app", guest_password="x").public_info()
    assert info["snapshotAt"] == snapshot_time() and snapshot_time().startswith("2026-")


def test_only_the_public_guest_sign_in_is_exempt_from_lockout():
    from coinhelm.demo import guest_sign_in_exempt_from_lockout

    demo = DemoConfig(enabled=True, guest_email="demo@coinhelm.app", guest_password="x")
    assert guest_sign_in_exempt_from_lockout(demo, " Demo@CoinHelm.app ")
    assert not guest_sign_in_exempt_from_lockout(demo, "owner@example.com")
    assert not guest_sign_in_exempt_from_lockout(DemoConfig(), "demo@coinhelm.app")


def test_working_grid_result_without_exchange_keys_is_unconfirmed_not_an_error():
    from coinhelm.api import unconfirmed_working_economics

    view = {"symbols": [
        {"run_id": "r", "symbol": "ADAUSDT", "cycle_number": 1, "cycle_generation": "g1", "status": "RUNNING"},
        {"run_id": "r", "symbol": "XRPUSDT", "cycle_number": 2, "cycle_generation": "g2", "status": "STOPPED"},
    ]}
    assert unconfirmed_working_economics(view, "Exchange keys are not filled in.") == [{
        "run_id": "r", "symbol": "ADAUSDT", "cycle_number": 1, "cycle_generation": "g1",
        "accounting": {"status": "UNCONFIRMED", "message": "Exchange keys are not filled in."},
    }]
