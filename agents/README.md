# Agent rules

Rules for AI coding agents (and a checklist for human reviewers of their work) in this
repository. The root [`AGENTS.md`](../AGENTS.md) is the entry point most agent tools read
automatically; these files hold the detail.

| File | Covers |
|---|---|
| [security.md](security.md) | Secrets, exchange keys, authentication, untrusted input, dependencies |
| [trading-safety.md](trading-safety.md) | Orders, positions, margin, live vs demo accounts, idempotency |
| [data.md](data.md) | Database access, migrations, demo data, personal data |
| [workflow.md](workflow.md) | Scope, tests, commits, language, reporting |

Each rule says **what** to do and **why**, and points at the code that enforces it where
there is any. The paths quoted in these files are checked by `frontend/tests/agents.test.mjs`,
so a rule cannot silently refer to code that no longer exists.

When a rule and a request conflict, the agent stops and asks; it does not pick the
interpretation that lets it continue.
