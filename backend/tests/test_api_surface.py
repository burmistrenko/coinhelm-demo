"""The portfolio edition exposes grid, dashboard, market, report and profile APIs only."""
from __future__ import annotations

import importlib
import pkgutil

import coinhelm
from fastapi import FastAPI

from coinhelm.api import router


def _paths() -> list[str]:
    app = FastAPI()
    app.include_router(router)
    return list(app.openapi()["paths"])


def test_every_backend_module_imports():
    failed = []
    for module in pkgutil.walk_packages(coinhelm.__path__, "coinhelm."):
        try:
            importlib.import_module(module.name)
        except Exception as exc:  # pragma: no cover - reported below
            failed.append(f"{module.name}: {exc!r}")
    assert failed == []


def test_removed_product_areas_have_no_endpoints():
    paths = _paths()
    assert [path for path in paths if "/calculator" in path or "/admin" in path] == []


def test_core_product_areas_are_served():
    paths = _paths()
    for prefix in ("/api/auth/", "/api/dashboard", "/api/market", "/api/grid/", "/api/profile"):
        assert any(path.startswith(prefix) for path in paths), prefix
