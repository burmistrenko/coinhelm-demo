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
    config = load_demo_config({"enabled": True, "guest_email": " Demo@CoinHelm.app ",
                               "guest_password": "guest-pass", "snapshot_label": "2026-12-06"})
    assert config.public_info() == {"enabled": True, "guestEmail": "demo@coinhelm.app",
                                    "guestPassword": "guest-pass", "snapshot": "2026-12-06"}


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
