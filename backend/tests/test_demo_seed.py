"""Demo data set: shape of the committed file and the loader's behaviour."""
from __future__ import annotations

import gzip
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from coinhelm.cli.demo_seed import load_rows, owner_id, seed

DATA = Path(__file__).resolve().parents[2] / "deploy" / "demo" / "closed_grids.jsonl.gz"


@pytest.fixture(scope="module")
def rows():
    return load_rows(DATA)


def test_data_set_contains_both_accounts_without_credentials(rows):
    accounts = [row["row"] for row in rows if row["table"] == "exchange_connections"]
    assert sorted((account["title"], account["exchange"]) for account in accounts) == [
        ("Binance Demo", "BINANCE"), ("Bybit Demo", "BYBIT")]
    for account in accounts:
        assert account["trading_mode"] == "DEMO"
        assert not any("cipher" in key or "secret" in key for key in account)


def test_data_set_has_all_three_grid_types(rows):
    long_runs = {row["row"]["id"] for row in rows if row["table"] == "grid_runs"}
    signed = Counter(row["row"]["plan"].get("gridType", "NEUTRAL") for row in rows if row["table"] == "neutral_grid_runs")
    assert len(long_runs) >= 2 and signed["SHORT"] >= 2 and signed["NEUTRAL"] >= 2


def test_every_completed_cycle_has_an_exchange_verified_result(rows):
    snapshots = [row["row"] for row in rows if row["table"] == "completed_economic_snapshots"]
    assert snapshots and all(item["ready"] and item["verified_at"] for item in snapshots)
    nets = [Decimal(str(item["payload"].get("net_pnl_usdt") or item["payload"].get("net_pnl_market_usdt") or 0))
            for item in snapshots]
    assert any(net > 0 for net in nets) and any(net < 0 for net in nets)


def test_data_set_holds_no_personal_or_untranslated_text():
    text = gzip.open(DATA, "rt", encoding="utf-8").read()
    assert not re.search("[\\u0400-\\u04ff]", text)
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", text)
    for original in ("Bybit Demo SUB", "Binance-demo"):
        assert original not in text


class FakeConnection:
    def __init__(self, existing=False, tables=("users", "user_preferences", "exchange_connections", "grid_runs")):
        self.existing, self.tables, self.statements = existing, tables, []

    def execute(self, query, params=None):
        text = query if isinstance(query, str) else repr(query)
        self.statements.append((text, params))
        return self

    # Rows are dictionaries, as with the application's dict_row connections.
    def fetchone(self):
        return {"?column?": 1} if self.existing and "FROM users" in self.statements[-1][0] else None

    def fetchall(self):
        last = self.statements[-1][0]
        if "information_schema.tables" in last:
            return [{"table_name": name} for name in self.tables]
        if "information_schema.columns" in last:
            return [{"table_name": "grid_commands", "column_name": "id"}]
        return []


SAMPLE = [
    {"table": "exchange_connections", "row": {"id": "a", "user_id": "u1", "title": "Bybit Demo"}},
    {"table": "grid_runs", "row": {"id": "r1", "user_id": "u1"}},
]


def test_owner_must_be_a_single_user():
    assert owner_id(SAMPLE) == "u1"
    with pytest.raises(ValueError):
        owner_id(SAMPLE + [{"table": "exchange_connections", "row": {"id": "b", "user_id": "u2"}}])


def test_seed_creates_guest_and_loads_rows():
    connection = FakeConnection()
    result = seed(connection, SAMPLE, guest_email="demo@coinhelm.app", password_hash="hash")
    assert result == Counter({"exchange_connections": 1, "grid_runs": 1})
    executed = " | ".join(text for text, _ in connection.statements)
    assert "INSERT INTO users" in executed and "session_replication_role = replica" in executed
    assert "setval" in executed and "OVERRIDING SYSTEM VALUE" in executed
    assert "INSERT INTO exchange_history_sync" in executed
    user_insert = next(params for text, params in connection.statements if text.startswith("INSERT INTO users"))
    assert user_insert == ("u1", "demo@coinhelm.app", "hash")


def test_seed_is_idempotent():
    connection = FakeConnection(existing=True)
    assert seed(connection, SAMPLE, guest_email="demo@coinhelm.app", password_hash="hash") == Counter(skipped=1)
    assert not any(text.startswith("INSERT") for text, _ in connection.statements)


def test_seed_rejects_unknown_tables():
    with pytest.raises(ValueError):
        seed(FakeConnection(tables=("users",)), SAMPLE, guest_email="demo@coinhelm.app", password_hash="hash")
