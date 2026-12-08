"""Read-only demo mode.

When ``[demo] enabled = true`` the whole instance becomes a public, read-only
showcase: every state-changing request is refused except signing in and out,
and the login page offers the guest credentials from the configuration.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path

READ_ONLY_MESSAGE = "This is a read-only demo. Changes are disabled."
READ_ONLY_CODE = "DEMO_READ_ONLY"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Session endpoints write only the caller's own login session.
ALLOWED_WRITES = frozenset({"/api/auth/login", "/api/auth/refresh", "/api/auth/logout", "/api/auth/session"})


@dataclass(frozen=True)
class DemoConfig:
    enabled: bool = False
    guest_email: str = ""
    guest_password: str = ""
    snapshot_label: str = ""
    account_snapshot_file: str = "/app/demo/account_snapshot.json"

    def public_info(self) -> dict:
        if not self.enabled:
            return {"enabled": False}
        return {
            "enabled": True,
            "guestEmail": self.guest_email,
            "guestPassword": self.guest_password,
            "snapshot": self.snapshot_label,
            "snapshotAt": snapshot_time(),
        }


def guest_sign_in_exempt_from_lockout(config: DemoConfig, email: str) -> bool:
    """The guest password is public on the demo, so locking it after failed attempts protects
    nothing and would let anyone lock every visitor out by typing a wrong password."""
    return config.enabled and email.strip().lower() == config.guest_email


def load_demo_config(section: dict | None) -> DemoConfig:
    section = section or {}
    config = DemoConfig(
        enabled=bool(section.get("enabled", False)),
        guest_email=str(section.get("guest_email") or "").strip().lower(),
        guest_password=str(section.get("guest_password") or ""),
        snapshot_label=str(section.get("snapshot_label") or "").strip(),
        account_snapshot_file=str(section.get("account_snapshot_file") or DemoConfig.account_snapshot_file),
    )
    if config.enabled and not (config.guest_email and config.guest_password):
        raise ValueError("[demo] requires guest_email and guest_password when enabled.")
    return config


def is_allowed(method: str, path: str) -> bool:
    return method.upper() in SAFE_METHODS or path.rstrip("/") in ALLOWED_WRITES


class DemoReadOnlyMiddleware:
    """ASGI middleware that refuses every state-changing API request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or is_allowed(scope["method"], scope["path"]):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": READ_ONLY_MESSAGE, "code": READ_ONLY_CODE}).encode()
        await send({"type": "http.response.start", "status": 405, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
        ]})
        await send({"type": "http.response.body", "body": body})


# Placeholder account data (balances, positions, open orders) used instead of
# private exchange reads: the demo has no exchange API keys.
_account_snapshot: dict | None = None


def load_account_snapshot(path: str | Path) -> bool:
    global _account_snapshot
    file = Path(path)
    _account_snapshot = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else None
    return _account_snapshot is not None


def clear_account_snapshot() -> None:
    global _account_snapshot
    _account_snapshot = None


def account_snapshot(exchange: str, section: str) -> dict | None:
    """A copy of one dashboard section for the exchange, or None when not provided."""
    if _account_snapshot is None:
        return None
    sections = _account_snapshot.get(exchange) or {}
    if section not in sections:
        return None
    result = copy.deepcopy(sections[section])
    if section == "positions" and "openOrders" not in result:
        symbols = {position["symbol"] for position in result.get("positions", [])}
        orders = (sections.get("open-orders") or {}).get("openOrders", [])
        result["openOrders"] = [copy.deepcopy(order) for order in orders if order["symbol"] in symbols]
    return {"asOf": _account_snapshot.get("asOf"), **result}


def snapshot_time() -> str | None:
    """When the placeholder account data was read; running Grids are shown as of this moment."""
    return _account_snapshot.get("asOf") if _account_snapshot else None


def snapshot_value(exchange: str, name: str) -> dict | None:
    """A copy of a non-dashboard placeholder value (key masks, connection check)."""
    if _account_snapshot is None:
        return None
    value = (_account_snapshot.get(exchange) or {}).get(name)
    return copy.deepcopy(value) if value is not None else None
