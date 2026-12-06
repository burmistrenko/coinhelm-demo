"""Load the demo data set into an empty CoinHelm database.

The data set is a gzip file of JSON lines, ``{"table": ..., "row": {...}}``,
exported from real (exchange demo) accounts: closed grid runs with their
orders, cycles and exchange-verified results. Exchange identifiers are already
replaced and API keys are not included. The guest user named in ``[demo]``
becomes the owner of the data.
"""
from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from coinhelm.config import load_config
from coinhelm.database import Database
from coinhelm.security import SecurityService


def load_rows(path: str | Path) -> list[dict]:
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def owner_id(rows: list[dict]) -> str:
    owners = {row["row"]["user_id"] for row in rows if row["table"] == "exchange_connections"}
    if len(owners) != 1:
        raise ValueError("The data set must contain accounts of exactly one user.")
    return owners.pop()


def seed(connection, rows: list[dict], *, guest_email: str, password_hash: str) -> Counter:
    """Insert the guest user and the data set in one transaction; idempotent."""
    user_id = owner_id(rows)
    if connection.execute("SELECT 1 FROM users WHERE id = %s OR email = %s", (user_id, guest_email)).fetchone():
        return Counter(skipped=1)
    known = {row["table_name"] for row in connection.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'").fetchall()}
    unknown = {row["table"] for row in rows} - known
    if unknown:
        raise ValueError(f"Unknown tables in the data set: {sorted(unknown)}")
    connection.execute("INSERT INTO users (id, email, password_hash, role) VALUES (%s, %s, %s, 'user')",
                       (user_id, guest_email, password_hash))
    connection.execute("INSERT INTO user_preferences (user_id, theme) VALUES (%s, 'crypto-man') ON CONFLICT DO NOTHING",
                       (user_id,))
    # The rows reference each other in every direction; load them as a snapshot
    # without firing triggers or foreign-key checks (requires the database owner).
    # Exported identity values are kept (OVERRIDING SYSTEM VALUE) and the
    # identity/serial counters are moved past them afterwards.
    connection.execute("SET LOCAL session_replication_role = replica")
    inserted = Counter()
    for row in rows:
        table = sql.Identifier(row["table"])
        connection.execute(sql.SQL("INSERT INTO {} OVERRIDING SYSTEM VALUE SELECT * FROM jsonb_populate_record(NULL::{}, %s) "
                                   "ON CONFLICT DO NOTHING")
                           .format(table, table), (Jsonb(row["row"]),))
        inserted[row["table"]] += 1
    # The archived closes are the account's complete history in the demo.
    for account in (row["row"] for row in rows if row["table"] == "exchange_connections"):
        connection.execute(
            """INSERT INTO exchange_history_sync
                   (exchange_connection_id, symbol, requested_ms, verified_ms, initialized, synced_at)
               VALUES (%s, '*', 0, 0, true, now())
               ON CONFLICT (exchange_connection_id, symbol)
               DO UPDATE SET initialized = true, synced_at = now(), last_error = NULL""", (account["id"],))
    _advance_sequences(connection)
    return inserted


def _advance_sequences(connection) -> None:
    for row in connection.execute("""
            SELECT c.table_name, c.column_name FROM information_schema.columns c
            WHERE c.table_schema = 'public'
              AND (c.is_identity = 'YES' OR starts_with(c.column_default, 'nextval('))""").fetchall():
        table, column = row["table_name"], row["column_name"]
        connection.execute(sql.SQL(
            "SELECT setval(pg_get_serial_sequence(%s, %s), GREATEST(COALESCE((SELECT max({}) FROM {}), 0), 1))",
        ).format(sql.Identifier(column), sql.Identifier(table)), (table, column))


def realign_snapshots(database) -> int:
    """Re-key the exchange-verified results to the loaded rows.

    Each stored result carries a fingerprint of the cycle's source rows (order
    identifiers, statuses). Identifiers were replaced when the data set was
    exported, so the fingerprints are recomputed here with the application's
    own function; otherwise the results would be treated as outdated.
    """
    from coinhelm.completed_economics import collect

    with database.connect() as connection:
        accounts = connection.execute("SELECT * FROM exchange_connections").fetchall()
    updated = 0
    for account in accounts:
        sources = [source for source in collect(database, account) if source.kind != "CALCULATOR"]
        with database.connect() as connection:
            for source in sources:
                fingerprint = source.fingerprint
                updated += connection.execute(
                    """UPDATE completed_economic_snapshots SET source_hash = %s, verified_source_hash = %s
                       WHERE exchange_connection_id = %s AND kind = %s AND entity_id = %s AND symbol = %s
                         AND cycle_number = %s AND verified_at IS NOT NULL""",
                    (fingerprint, fingerprint, account["id"], *source.key)).rowcount
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the CoinHelm demo data set")
    parser.add_argument("--config", required=True)
    parser.add_argument("--data", required=True, help="gzip JSON-lines data set")
    parser.add_argument("--if-enabled", action="store_true",
                        help="exit quietly when demo mode is off (for container start-up)")
    args = parser.parse_args()

    config = load_config(args.config)
    if not config.demo.enabled:
        if args.if_enabled:
            return
        raise SystemExit("[demo] is not enabled in the configuration; refusing to load demo data.")
    rows = load_rows(args.data)
    password_hash = SecurityService(config.security).hash_password(config.demo.guest_password)
    database = Database(config.database)
    with database.connect() as connection:
        result = seed(connection, rows, guest_email=config.demo.guest_email, password_hash=password_hash)
    if result.get("skipped"):
        print("Demo data is already loaded; nothing changed.")
        return
    for table, count in sorted(result.items()):
        print(f"{count:6} {table}")
    print(f"Loaded {sum(result.values())} rows for {config.demo.guest_email}.")
    print(f"Re-keyed {realign_snapshots(database)} exchange-verified results.")


if __name__ == "__main__":
    main()
