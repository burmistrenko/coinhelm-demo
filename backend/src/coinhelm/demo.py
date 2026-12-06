"""Read-only demo mode.

When ``[demo] enabled = true`` the whole instance becomes a public, read-only
showcase: every state-changing request is refused except signing in and out,
and the login page offers the guest credentials from the configuration.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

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

    def public_info(self) -> dict:
        if not self.enabled:
            return {"enabled": False}
        return {
            "enabled": True,
            "guestEmail": self.guest_email,
            "guestPassword": self.guest_password,
            "snapshot": self.snapshot_label,
        }


def load_demo_config(section: dict | None) -> DemoConfig:
    section = section or {}
    config = DemoConfig(
        enabled=bool(section.get("enabled", False)),
        guest_email=str(section.get("guest_email") or "").strip().lower(),
        guest_password=str(section.get("guest_password") or ""),
        snapshot_label=str(section.get("snapshot_label") or "").strip(),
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
