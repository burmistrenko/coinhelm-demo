# Architecture

CoinHelm is a self-hosted application for grid trading on USDT-margined
perpetual futures. It is split into a web API, a dedicated grid worker and a
PostgreSQL database, packaged with Docker Compose.

```
 Browser ──REST──► app (FastAPI + compiled React UI) ──► PostgreSQL ◄── grid-worker
                        │ read-only exchange calls                     │ order writes,
                        ▼                                              ▼ reconciliation
                  Bybit V5 / Binance USDⓈ-M  ◄─────────────────────────┘
```

## Services

| Service | Responsibility |
|---|---|
| `app` | HTTP API, authentication, profile and exchange accounts, dashboard and market reads, grid quotes and user commands. Serves the compiled web interface. |
| `grid-worker` | The only component that places, amends or cancels grid orders. Executes commands written by the API, supervises running grids and reconciles them with the exchange. Started explicitly; the API refuses to start a grid without a live worker heartbeat. |
| `db` | PostgreSQL 16. Schema is managed by append-only SQL migrations applied on container start. |

The API and the worker communicate only through the database: the API records
a command (start, stop, add coin, pause BUY, change protection, …), the worker
claims and executes it and writes the result back. Every command carries a
request identity, so a retried or double-clicked action is applied once.

## Exchange layer

`backend/src/coinhelm/exchange/` contains one adapter per exchange behind a
shared protocol (`interface.py`): wallet balance, positions, open orders,
order/execution history, fee rates, instrument rules, tickers, order placement,
amendment and cancellation, leverage, margin and TP/SL.

* **Bybit V5** — unified account, linear USDT perpetuals.
* **Binance USDⓈ-M Futures** — One-way mode, Single-Asset USDT margin,
  isolated margin per symbol, BNB fee discount tracked separately from USDT.

Each saved account selects its exchange and Demo/Live mode; both exchanges can
be used side by side. Exchange base URLs come only from the operator's
configuration file, never from user input, so stored credentials cannot be
redirected to another host.

Order state is reconciled through REST snapshots. Private WebSocket streams
(order, execution, position) wake the worker immediately, but stream events are
never stored as financial truth on their own; a REST read confirms the result.
Reconciliation keeps running while a stream is disconnected.

A shared request budget, stored in a small SQLite file on a volume mounted into
both `app` and `grid-worker`, keeps the combined traffic within each exchange's
published rate limits and honours `Retry-After` / ban responses.

## Grid engine

Three strategies share the same building blocks:

* **Long grid** — BUY ladder below the entry, each filled BUY gets its own SELL
  above it; optional take-profit / stop-loss for the whole position.
* **Short grid** — the mirrored ladder for a short position.
* **Neutral grid** — a two-sided ladder around the current price.

Planning is done by pure functions that receive a complete set of exchange
facts (tick and lot size, fee rates, leverage tiers, wallet) and return a plan
or a blocking reason. The service layer collects the facts; the worker executes.

While a grid runs the worker can pause BUY orders, top up margin automatically
when liquidation distance drops below a threshold, apply downside protection,
place extra BUY orders, edit or cancel individual orders, restore cells after a
restart and run the "lifebuoy" recovery mode. Each of these is an explicit,
logged operation with its own request identity.

## Money and accounting

* All prices, quantities and amounts are `Decimal`; floats are not used for money.
* Results are built from exchange executions: fill price, quantity, fee and fee
  asset. Each SELL is matched to the exact BUY order that funded it, so a cell's
  profit uses that BUY's actual cost and fees.
* Funding is tracked separately. Missing funding is shown as unknown, never as zero.
* Fees paid in BNB keep their original asset; a USDT valuation is labelled as
  an estimate.
* Completed cycles are stored as verified snapshots and archived closed trades,
  so reports and history are read from the database instead of re-downloading
  exchange history on every page visit.

## Identity and secrets

* Passwords are hashed with Argon2id; login attempts are rate-limited.
* Access tokens are short-lived JWTs carrying the user's `auth_version`;
  changing the password invalidates all issued tokens.
* Browser sessions use a rotating refresh token in an HttpOnly, SameSite cookie;
  only its SHA-256 hash is stored.
* Exchange and OpenAI keys are encrypted with a deployment key (Fernet) before
  they reach the database. API responses return masked values only.
* Configuration is a single TOML file; secret values live in separate files
  mounted as Docker secrets. `scripts/init-local.sh` generates them locally;
  none of them are committed.

## Frontend

React 19 with MUI 7, built by Vite. Each page loads its blocks with independent
requests, so a slow exchange read does not block the rest of the screen. Every
API call is bound to the selected exchange account; switching accounts remounts
the page so a stale form cannot act on the wrong account.

The interface is available in English and Ukrainian. A Babel plugin wraps
display text at build time; translation never touches values, comparisons or
request payloads (see `frontend/i18n/README.md`).
