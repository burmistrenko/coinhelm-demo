# CoinHelm

[![CI](https://github.com/burmistrenko/coinhelm-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/burmistrenko/coinhelm-demo/actions/workflows/ci.yml)

**Self-hosted workspace for grid trading on crypto futures — Long, Short and Neutral grids on Bybit and Binance.**

CoinHelm is a full-stack application I built and use for my own trading: it plans a grid
from live exchange constraints, places and tracks the orders, protects the position while
the grid runs, and keeps an exchange-reconciled record of every completed cycle.

> **About this repository.** This is the portfolio edition of a private project. Live
> trading is disabled here; the public demo shows real completed grids from my demo
> accounts and a snapshot of running grids, while market data is live from public
> exchange APIs. No API keys are stored in the demo.

**Live demo:** https://demo.coinhelm.pro — sign in as the pre-filled guest.

## Screenshots

### Dashboard

Balances, positions with liquidation distance, open orders (Binance, Black & Gold theme).

![Dashboard](docs/screenshots/dashboard.png)

---

### Long Grid in progress

Prices, cycle result, grid parameters, margin budget and protection for each coin.

![Long Grid in progress](docs/screenshots/long-grid.png)

---

### Neutral Grid in progress

BUY and SELL cells resting on the exchange around the grid centre (Bybit).

![Neutral Grid in progress](docs/screenshots/neutral-grid.png)

---

### Analysis and reports

NET by coin and completed Grids reconciled with exchange records.

![Analysis and reports](docs/screenshots/reports.png)

---

### Volatility top 30

The ranking used to choose coins for a Grid.

![Volatility top 30](docs/screenshots/volatility.png)

---

### Market

Live price change of several coins on one chart, from public exchange data.

![Market](docs/screenshots/market.png)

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
  src/
    app/                 account context, theme, session bootstrap, notifications
    api/                 HTTP client
    pages/               one component per route
    components/          shared UI (dialogs, notices, account gate)
    features/            grid, dashboard, market, reports, positions, liquidation, exchange
    i18n/                English/Ukrainian catalogs and display helpers
  i18n/                  translation build plugin and catalog check
deploy/                  container entrypoint, demo data, example configuration, single-server setup (server/)
docs/                    architecture and integration notes
agents/                  rules for AI coding agents: security, trading safety, data, workflow
AGENTS.md                entry point for agent tools (CLAUDE.md points here)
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

## Read-only demo mode

Setting `[demo] enabled = true` in the configuration turns an instance into a public
showcase: the server refuses every state-changing request except signing in and out
(HTTP 405, `DEMO_READ_ONLY`), the client does not send such requests at all, the login
page pre-fills the guest credentials and offers *Continue as guest*, and every page
shows a read-only banner. With the flag off the application behaves normally.

## Deploy the demo

A single Linux server with Docker runs the public demo: PostgreSQL, the image published by CI
and [Caddy](https://caddyserver.com/) in front, which obtains and renews the HTTPS certificate.
Only ports 80 and 443 are exposed.

```bash
git clone https://github.com/burmistrenko/coinhelm-demo.git
cd coinhelm-demo/deploy/server
./init.sh demo.example.com   # secrets, config and site address; without a domain: <ip>.sslip.io
docker compose up -d
```

`init.sh` generates the database password and keys into `secrets/` (git-ignored) and copies
[`config.toml.example`](deploy/server/config.toml.example) with demo mode on. Update with
`docker compose pull && docker compose up -d`. Day-to-day operation (logs, rollback, removing
the AWS resources) is in [docs/SERVER.md](docs/SERVER.md).

## Tests

```bash
pip install -e "backend[test]"   # once, Python 3.12
make test                        # frontend (node:test) and backend (pytest) suites
```

- `frontend/tests/` — layout rules for the feature-based structure, import integrity,
  every logic module loads, translation runtime (English source, Ukrainian display),
  wording contracts that other code depends on, a repository-wide check that the
  only Cyrillic text is the Ukrainian catalog, static checks (ESLint), the read-only
  demo guard, and display rules checked against the committed demo data (completion
  reasons, fees, open orders, polling cadence, icons).
- `backend/tests/` — every backend module imports, the API serves the product areas of
  this edition and nothing else, and every status message matched later by prefix
  (`LIKE 'prefix%'`, `startswith`) is still produced verbatim by some code path.
  Demo mode: configuration, the write guard, the seed loader, and consistency of the
  demo data (equity = wallet + unrealised PnL, position PnL from entry, mark and size,
  margin in use, protective prices on the right side of the market, references between
  imported rows).

### Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs both suites and the frontend
build on every push and pull request. After they pass on `main`, it builds the container
image for `linux/amd64` and `linux/arm64` and publishes it to GitHub Container Registry as
`ghcr.io/burmistrenko/coinhelm-demo` (`latest` and the short commit SHA). Servers pull the
published image instead of building it, so even a 1 GB machine can run the demo.

## Status

Actively developed and used on exchange demo accounts. This edition is published for
review purposes.

## License

No license is granted. All rights reserved by the author.
