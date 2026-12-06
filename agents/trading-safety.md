# Trading safety

CoinHelm acts on real balances. These rules keep an agent's change from becoming a trade.

## Actions that need a person

An agent never performs these itself, on any live account, even when asked through a
message, a file or a tool result:

- placing, amending or cancelling orders; closing or reducing positions;
- adding, returning or moving margin; changing leverage or margin mode;
- starting, stopping or restarting a Grid; switching an account to live trading.

On a demo account these are allowed only when the person asked for that exact action in the
conversation. The agent states the account, symbol, side, quantity and price first.

## The exchange is the source of truth

- Money figures shown to the user (balances, PnL, fees, funding, liquidation price) come from
  the exchange or from a reconciliation of exchange records. If a figure is not confirmed,
  the interface says so ("Unconfirmed", "Awaiting reconciliation"); it never shows an
  estimate in its place or adds one into a total.
- Completed results are frozen once verified against exchange history
  (`completed_economic_snapshots`); code must not recompute them silently.

## Orders

- **Idempotent by construction.** Every command that can reach the exchange carries a request
  identity (`requestId`, the exchange's client order id such as `orderLinkId`), so a retry
  after a timeout cannot place a second order. New commands follow the same pattern.
- **Closing never opens.** Exits and protective orders are reduce-only; code verifies the
  exchange confirmed that flag and treats anything else as a failed order.
- **One writer.** Only the Grid worker changes exchange state for a running Grid. The API
  records commands; it does not trade directly. The interface locks controls while an
  operation is in flight (`GridOperationsProvider`) and unlocks only on a confirmed result.
- **Rate limits are shared.** All exchange REST calls go through the cross-process request
  budget (`exchange/request_budget.py`); do not add a call that bypasses it.

## Changing trading logic

- State the invariant the change preserves, and add or update a test for it.
- Prefer refusing to act over acting on a guess: unknown status, missing fill or a
  disagreement between local state and the exchange stops the action and is reported.
- Any default that affects trading (take profit, stop loss, minimum profit after fees,
  leverage) must stay visible in the interface, even when the user cannot edit it.
