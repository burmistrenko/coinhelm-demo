from __future__ import annotations

import argparse
from pathlib import Path

from coinhelm.config import load_config
from coinhelm.database import Database


def apply_migrations(config_path: str, migrations_dir: str) -> list[str]:
    config = load_config(config_path)
    database = Database(config.database)
    directory = Path(migrations_dir).resolve()
    files = sorted(directory.glob("*.sql"))
    applied_now: list[str] = []
    with database.connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        applied = {
            row["filename"]
            for row in connection.execute("SELECT filename FROM schema_migrations").fetchall()
        }
        for path in files:
            if path.name in applied:
                continue
            connection.execute(path.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO schema_migrations (filename) VALUES (%s)",
                (path.name,),
            )
            applied_now.append(path.name)
    return applied_now


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply CoinHelm database migrations")
    parser.add_argument("--config", required=True)
    parser.add_argument("--migrations-dir", required=True)
    args = parser.parse_args()
    for filename in apply_migrations(args.config, args.migrations_dir):
        print(f"Applied {filename}")


if __name__ == "__main__":
    main()
