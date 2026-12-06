# CoinHelm

**Self-hosted workspace for grid trading on crypto futures — Long, Short and Neutral grids on Bybit and Binance.**

CoinHelm is a full-stack application I built and use for my own trading: it plans a grid
from live exchange constraints, places and tracks the orders, protects the position while
the grid runs, and keeps an exchange-reconciled record of every completed cycle.

> **About this repository.** This is the portfolio edition of a private project. Live
> trading is disabled here; the public demo shows real completed grids from my demo
> accounts and a snapshot of running grids, while market data is live from public
> exchange APIs. No API keys are stored in the demo.

## Highlights

- **Three grid strategies.** Long, Short and Neutral grids with their own lifecycle:
  preflight quote, start, add/remove coins, pause BUY, keep or close the position, stop.
- **Two exchanges behind one adapter.** Bybit V5 (USDT perpetuals) and Binance USDⓈ-M
  Futures share a single adapter protocol — tickers, instruments, fees, orders, executions,
  positions, margin and TP/SL.
- **Protection while the grid runs.** Liquidation-distance monitoring, automatic margin
  top-up, downside protection, extra BUY, a "lifebuoy" recovery mode, order price edits
  and cancellation with explicit destination, cell restoration after restarts.
- **Exchange facts first.** Profit, fees and funding are taken from exchange executions and
  reconciled per cycle. Estimates are labelled as estimates and are never added to totals.
- **Safe order handling.** Every write has an idempotent request identity; uncertain outcomes
  are reconciled with the exchange before anything is resent. A shared request budget keeps
  the app and the worker inside exchange rate limits.
- **Dashboard, market and reports.** Balances, positions and open orders; candlestick charts
  and market comparison; optional OpenAI news/volatility analysis; completed-grid reports.
- **Profile and keys.** Per-user accounts, encrypted exchange credentials, connection
  checks, two interface themes, English and Ukrainian interface.

## Architecture

```
 Browser (React + MUI)
        │  REST
        ▼
 app  ── FastAPI API + compiled web interface ──┐
        │                                       │ public market data
        ▼                                       ▼
 PostgreSQL  ◄── commands / runs / ledger ──  grid-worker ──► Bybit V5 / Binance USDⓈ-M
                                              (sole owner of grid order writes,
                                               REST reconciliation + private WebSocket)
```

- **Backend:** Python 3.12, FastAPI, psycopg 3, PostgreSQL 16, httpx, websockets.
  Money and quantities are `Decimal` end to end.
- **Grid worker:** a separate process that executes grid commands created by user actions
  in the interface. The API never sends grid orders itself.
- **Frontend:** React 19, MUI 7, Vite, lightweight-charts, i18next with a build-time
  Babel plugin for presentation-only translation.
- **Security:** Argon2id password hashes, short-lived JWTs with rotating HttpOnly refresh
  sessions, exchange keys encrypted at rest, secrets mounted as files and never committed.
- **Delivery:** Docker Compose (`app`, `db`, optional `grid-worker`), SQL migrations.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Repository layout

```
backend/
  src/coinhelm/          API, grid engine, accounting, exchange adapters (exchange/)
  migrations/            PostgreSQL schema migrations
frontend/
  src/                   pages, components, display logic
  i18n/                  translation build plugin and catalog check
deploy/                  container entrypoint and example configuration
docs/                    architecture and integration notes
```

## Run locally

Requirements: Docker with Compose and OpenSSL.

```bash
make local-init     # generates local secrets and config (ignored by Git)
make local-up       # builds and starts app + db
```

The interface is available at `http://localhost:8080`. Create the first administrator:

```bash
docker compose exec app coinhelm-bootstrap-admin \
  --config /app/config/config.toml --email you@example.com
```

Grid execution stays off until the worker is started explicitly:

```bash
docker compose --profile grid up -d grid-worker
```

## Status

Actively developed and used on exchange demo accounts. This edition is published for
review purposes.

## License

No license is granted. All rights reserved by the author.
