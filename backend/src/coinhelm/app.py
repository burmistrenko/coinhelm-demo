from __future__ import annotations

from pathlib import Path
import threading
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import AppConfig
from .demo import DemoReadOnlyMiddleware, load_account_snapshot
from .database import DATABASE_UNAVAILABLE_MESSAGE, Database
from .security import SecurityService


def create_app(config: AppConfig, *, frontend_dir: str | Path | None = None,
               binance_preflight: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application):
        # A controlled API-only rollout can preserve existing exchange settings
        # and streams by omitting the startup preflight. Explicit checks remain.
        if not binance_preflight:
            yield
            return
        # Exchange checks run in the background so an unavailable exchange
        # cannot prevent login, health checks or an existing Bybit worker.
        stop = threading.Event()
        def initialize_binance():
            from .binance_facts import check_binance_account
            try:
                with application.state.database.connect() as connection:
                    accounts = connection.execute("SELECT * FROM exchange_connections WHERE exchange='BINANCE' AND verification_status='ok' AND api_key_ciphertext IS NOT NULL ORDER BY id").fetchall()
                for account in accounts:
                    if stop.is_set():
                        break
                    check_binance_account(config.exchange,application.state.security,
                                          application.state.database,account)
            except Exception:
                pass  # Explicit account check can be retried from the profile.
        thread = threading.Thread(target=initialize_binance,name='binance-preflight',daemon=True)
        thread.start()
        yield
        stop.set()

    app = FastAPI(
        title="CoinHelm API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.config = config
    app.state.database = Database(config.database)
    app.state.security = SecurityService(config.security)

    @app.exception_handler(psycopg.Error)
    async def database_error(_request, _error):
        return JSONResponse(
            status_code=503,
            content={"detail": DATABASE_UNAVAILABLE_MESSAGE},
        )

    if config.http.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.http.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    if config.demo.enabled:
        app.add_middleware(DemoReadOnlyMiddleware)
        load_account_snapshot(config.demo.account_snapshot_file)

    app.include_router(router)

    if frontend_dir:
        directory = Path(frontend_dir).resolve()
        assets = directory / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")
        index = directory / "index.html"
        if index.is_file():
            @app.get("/{path:path}", include_in_schema=False)
            def frontend(path: str):
                if path == "api" or path.startswith("api/"):
                    raise HTTPException(status_code=404, detail="API route not found")
                requested = directory / path
                if path and requested.is_file() and directory in requested.resolve().parents:
                    return FileResponse(requested)
                return FileResponse(index)

    return app
