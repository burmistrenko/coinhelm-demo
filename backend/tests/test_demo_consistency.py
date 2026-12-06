"""Demo data tells one consistent story: the numbers add up the way an exchange reports them.

The placeholder account data was read from the exchange while the demo Grids were running, so
balances, positions and orders come from separate requests a moment apart; checks that combine
them allow for that small drift.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from coinhelm.cli.demo_seed import load_rows

DEMO = Path(__file__).resolve().parents[2] / "deploy" / "demo"
SNAPSHOT = json.loads((DEMO / "account_snapshot.json").read_text(encoding="utf-8"))
EXCHANGES = ("BYBIT", "BINANCE")


def _d(value) -> Decimal:
    return Decimal(str(value or 0))


@pytest.fixture(scope="module")
def rows():
    return load_rows(DEMO / "closed_grids.jsonl.gz")


def _table(rows, name):
    return [item["row"] for item in rows if item["table"] == name]


# Placeholder account data


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_equity_is_wallet_plus_unrealised_pnl(exchange):
    account = SNAPSHOT[exchange]["summary"]["account"]
    assert _d(account["equity"]) == _d(account["walletBalance"]) + _d(account["unrealisedPnl"])


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_account_unrealised_pnl_is_the_sum_of_positions(exchange):
    account = SNAPSHOT[exchange]["summary"]["account"]
    positions = SNAPSHOT[exchange]["positions"]["positions"]
    drift = Decimal("0.5")  # USDT: the mark price moves between the balance and the position request
    assert abs(sum(_d(item["unrealisedPnl"]) for item in positions) - _d(account["unrealisedPnl"])) < drift


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_position_pnl_follows_from_entry_mark_and_size(exchange):
    for item in SNAPSHOT[exchange]["positions"]["positions"]:
        direction = 1 if item["side"] == "Buy" else -1
        expected = (_d(item["markPrice"]) - _d(item["avgPrice"])) * _d(item["size"]) * direction
        assert abs(expected - _d(item["unrealisedPnl"])) < Decimal("0.01"), item["symbol"]


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_available_balance_is_wallet_minus_margin_in_use(exchange):
    account = SNAPSHOT[exchange]["summary"]["account"]
    positions = SNAPSHOT[exchange]["positions"]["positions"]
    assert _d(account["walletBalance"]) - _d(account["inWorkUsdt"]) == _d(account["availableUsdt"])
    assert _d(account["inWorkUsdt"]) >= sum(_d(item["allocatedMargin"]) for item in positions)


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_protective_prices_sit_on_the_right_side_of_the_market(exchange):
    for item in SNAPSHOT[exchange]["positions"]["positions"]:
        mark, liquidation = _d(item["markPrice"]), _d(item["liquidationPrice"])
        take_profit = _d(item["takeProfit"]) if item["takeProfit"] else None
        if item["side"] == "Buy":
            assert liquidation < mark and (take_profit is None or take_profit > mark), item["symbol"]
        else:
            assert liquidation > mark and (take_profit is None or take_profit < mark), item["symbol"]


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_resting_orders_sit_on_the_passive_side_of_the_market(exchange):
    for order in SNAPSHOT[exchange]["open-orders"]["openOrders"]:
        price, market = _d(order["price"]), _d(order["currentPrice"])
        assert (price < market) if order["side"] == "Buy" else (price > market), order["orderId"]


@pytest.mark.parametrize("exchange", EXCHANGES)
def test_open_orders_quote_the_position_mark(exchange):
    marks = {item["symbol"]: _d(item["markPrice"]) for item in SNAPSHOT[exchange]["positions"]["positions"]}
    for order in SNAPSHOT[exchange]["open-orders"]["openOrders"]:
        if order["symbol"] in marks:
            # last trade price against mark price, read a moment apart
            assert abs(_d(order["currentPrice"]) / marks[order["symbol"]] - 1) < Decimal("0.002"), order["orderId"]


def test_binance_account_check_matches_the_balance_cards():
    account = SNAPSHOT["BINANCE"]["summary"]["account"]
    check = SNAPSHOT["BINANCE"]["binancePreflight"]
    assert check["usdtBalance"] == account["walletBalance"]
    assert check["usdtAvailableBalance"] == account["availableUsdt"]
    assert check["fees"]["bnbBalance"] == account["bnbBalance"]


# Imported history


def test_binance_is_the_default_account_with_the_gold_theme(rows):
    accounts = {item["id"]: item for item in _table(rows, "exchange_connections")}
    selected = [item for item in _table(rows, "module_exchange_accounts") if item["module"] == "GRID"]
    assert len(selected) == 1
    account = accounts[selected[0]["exchange_connection_id"]]
    assert account["exchange"] == "BINANCE" and account["theme"] == "quiet-luxury"


def test_every_account_reference_points_to_a_loaded_account(rows):
    accounts = {item["id"] for item in _table(rows, "exchange_connections")}
    referenced = {item["row"]["exchange_connection_id"] for item in rows
                  if item["table"] != "exchange_connections" and item["row"].get("exchange_connection_id")}
    assert referenced and referenced <= accounts


def test_grid_calculations_are_listed_in_history(rows):
    studies = _table(rows, "grid_market_studies")
    assert studies and all(item["saved_at"] for item in studies)


def test_volatility_history_carries_numbers_only(rows):
    analyses = _table(rows, "market_analyses")
    assert analyses
    for item in analyses:
        assert not (item.get("content") or "").strip(), item["id"]


def test_history_includes_losses_and_a_liquidation(rows):
    reasons = {item["row"].get("close_method") for item in rows}
    assert {"LIQUIDATION", "TAKE_PROFIT"} <= reasons
    nets = [_d(item["payload"].get("net_pnl_usdt") or item["payload"].get("net_pnl_market_usdt"))
            for item in _table(rows, "completed_economic_snapshots")]
    assert sum(1 for net in nets if net < 0) >= 2


# Running Grids


def test_running_grids_cover_long_and_neutral_on_two_coins_each(rows):
    accounts = {item["id"]: item["exchange"] for item in _table(rows, "exchange_connections")}
    long_runs = [item for item in _table(rows, "grid_runs") if item["status"] == "RUNNING"]
    assert [accounts[item["exchange_connection_id"]] for item in long_runs] == ["BINANCE"]
    coins = {item["symbol"] for item in _table(rows, "grid_run_symbols") if item["run_id"] == long_runs[0]["id"]}
    assert len(coins) == 2
    neutral = [item for item in _table(rows, "neutral_grid_runs") if item["status"] != "STOPPED"]
    assert len({item["symbol"] for item in neutral}) == 2
    assert {accounts[item["exchange_connection_id"]] for item in neutral} == {"BYBIT"}


def test_every_open_order_belongs_to_a_running_grid(rows):
    grid_orders = {str(item["row"].get("exchange_order_id")) for item in rows
                   if item["table"] in ("grid_orders", "neutral_grid_orders")}
    for exchange in EXCHANGES:
        for order in SNAPSHOT[exchange]["open-orders"]["openOrders"]:
            assert order["orderId"] in grid_orders, (exchange, order["symbol"], order["side"], order["price"])
