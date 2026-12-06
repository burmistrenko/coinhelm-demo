# Instructions for coding agents

CoinHelm places and cancels real orders on crypto exchanges. A wrong change can move money,
leak an exchange key or close a position at the wrong price, so agents working in this
repository follow the rules in [`agents/`](agents/README.md). Read them before the first change.

Non-negotiable, in short:

1. **No secrets in output.** Never print, log, commit or paste keys, passwords, tokens or
   `deploy/local/config.toml`. Exchange keys exist only encrypted in the database.
2. **No money moves without a person.** An agent never places, cancels or amends orders,
   transfers margin or closes positions on a live account, and never enables live trading.
3. **The exchange is the source of truth for money.** Show what the exchange reported; do
   not substitute an estimate for a missing figure.
4. **Read-only by default.** Inspect the database in read-only sessions; change it only
   through a new numbered migration.
5. **A person approves every commit and push.** Run the tests first and report their output.

See also: [security](agents/security.md) · [trading safety](agents/trading-safety.md) ·
[data and database](agents/data.md) · [workflow](agents/workflow.md).
