"""Canonical Grid lot accounting shared by application and diagnostic tools.

Only a complete, flat-start, one-way LONG cycle with exact order ownership is
supported. Missing facts fail closed. No exchange writes belong in this module.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, Iterable, Mapping

VERSION = "GRID_LOTS_V1"
ZERO = Decimal("0")
BUY_ROLES = {"ENTRY", "CELL_BUY"}
SOURCE_SELL_ROLES = {"CELL_SELL", "RECOVERY_SELL"}
EXIT_ROLES = {"FINAL_TP", "FINAL_SL", "MANUAL_CLOSE", "FINAL_CLOSE", "PARTIAL_CLOSE"}


class LedgerError(ValueError):
    """No confirmed ledger may be published for this input."""


def number(value: Any, name: str) -> Decimal:
    # JSON inputs must retain exchange decimal strings, not binary floats.
    if isinstance(value, (float, bool)) or value is None:
        raise LedgerError(f"{name}: exact decimal required")
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise LedgerError(f"{name}: invalid decimal") from exc
    if not result.is_finite():
        raise LedgerError(f"{name}: non-finite decimal")
    return result


def identifier(value: Any, name: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise LedgerError(f"{name}: missing identity")
    return str(value)


def integer(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isdigit():
        raise LedgerError(f"{name}: exact nonnegative integer required")
    return int(value)


@dataclass(frozen=True)
class Scope:
    exchange: str
    account_id: str
    run_id: str
    symbol: str
    cycle_number: int

    def __post_init__(self):
        if self.exchange not in {"BINANCE", "BYBIT"}:
            raise LedgerError("Unsupported exchange")
        for name in ("account_id", "run_id", "symbol"):
            identifier(getattr(self, name), name)
        if not self.symbol.endswith("USDT"):
            raise LedgerError("Only linear USDT instruments are supported")
        if type(self.cycle_number) is not int or self.cycle_number < 0:
            raise LedgerError("Invalid cycle number")


@dataclass(frozen=True)
class Execution:
    scope: Scope
    execution_id: str
    order_id: str
    side: str
    quantity: Decimal
    quote_quantity: Decimal
    fee_asset: str
    fee: Decimal
    time_ms: int
    sequence: int | None = None

    def __post_init__(self):
        for name in ("execution_id", "order_id", "fee_asset"):
            identifier(getattr(self, name), name)
        for name in ("quantity", "quote_quantity", "fee"):
            object.__setattr__(self, name, number(getattr(self, name), name))
        if self.side not in {"BUY", "SELL"}:
            raise LedgerError("Unsupported execution side")
        if self.quantity <= ZERO or self.quote_quantity <= ZERO:
            raise LedgerError("Execution quantity/cost must be positive")
        if type(self.time_ms) is not int or self.time_ms < 0:
            raise LedgerError("Invalid execution time")
        if self.sequence is not None and type(self.sequence) is not int:
            raise LedgerError("Invalid execution sequence")


def normalize_execution(scope: Scope, row: Mapping[str, Any]) -> Execution:
    """Normalize a raw trade, retaining actual fee asset (no rate fallback).

    Scope is supplied by the caller's authenticated export, not inferred from
    matching prices/times. The caller must separately prove history completeness.
    Bybit funding/non-Trade executions are deliberately not treated as trades.
    """
    if row.get("symbol") != scope.symbol:
        raise LedgerError("Execution symbol mismatch")
    try:
        if scope.exchange == "BINANCE":
            if row["positionSide"] != "BOTH":
                raise LedgerError("Hedge executions are unsupported")
            return Execution(scope, identifier(row["id"], "id"),
                identifier(row["orderId"], "orderId"), row["side"],
                number(row["qty"], "qty"), number(row["quoteQty"], "quoteQty"),
                identifier(row["commissionAsset"], "commissionAsset"),
                number(row["commission"], "commission"), integer(row["time"], "time"), integer(row["id"], "id"))
        if row["execType"] != "Trade" or row["side"] not in {"Buy", "Sell"}:
            raise LedgerError("Only Bybit Trade BUY/SELL executions are supported")
        if "positionIdx" in row and str(row["positionIdx"]) != "0":
            raise LedgerError("Hedge executions are unsupported")
        return Execution(scope, identifier(row["execId"], "execId"),
            identifier(row["orderId"], "orderId"), row["side"].upper(),
            number(row["execQty"], "execQty"), number(row["execValue"], "execValue"),
            identifier(row["feeCurrency"], "feeCurrency"), number(row["execFee"], "execFee"),
            integer(row["execTime"], "execTime"))
    except (KeyError, ValueError, TypeError) as exc:
        if isinstance(exc, LedgerError):
            raise
        raise LedgerError("Incomplete/malformed execution") from exc


@dataclass(frozen=True)
class Binding:
    scope: Scope
    order_id: str
    role: str
    source_buy_order_id: str | None = None

    def __post_init__(self):
        identifier(self.order_id, "order_id")
        if self.role not in BUY_ROLES | EXIT_ROLES | SOURCE_SELL_ROLES:
            raise LedgerError("Unsupported order role")
        if self.role in SOURCE_SELL_ROLES:
            identifier(self.source_buy_order_id, "source_buy_order_id")
        elif self.source_buy_order_id is not None:
            raise LedgerError("Only CELL_SELL may bind a source BUY")


def source_sell_floor(scope: Scope, source_order_id: str, executions: Iterable[Execution], *,
                      source_quantity: Any, sell_quantity: Any, minimum_net: Any,
                      maker_rate: Any, fee_marks: Mapping[str, Any] | None = None,
                      position_average: Any = None) -> Decimal:
    """Safe for any FIFO slice of this exact, fully executed BUY order.

    Different BUY fills need not have identical prices. Use the greatest actual
    acquisition cost plus actual fee per unit, not the aggregate position's
    average or a guessed opening fee. This intentionally conservative bound
    needs no invented execution-to-resting-SELL allocation. An explicit positive
    position_average replaces only the acquisition price with that basis; exact
    source validation and worst actual fee per unit are retained.
    """
    # Opted-in average pricing changes only the acquisition basis. Exact source
    # identity/quantity and actual fee validation remain mandatory.
    average = None if position_average is None else number(position_average, "position average")
    if average is not None and average <= ZERO:
        raise LedgerError("Invalid position average")
    expected = number(source_quantity, "source quantity")
    quantity = number(sell_quantity, "SELL quantity")
    minimum = number(minimum_net, "minimum NET")
    maker = number(maker_rate, "maker rate")
    if expected <= ZERO or quantity <= ZERO or quantity > expected or minimum < ZERO or not ZERO <= maker < 1:
        raise LedgerError("Invalid source SELL economics")
    unique = {}
    for execution in executions:
        if execution.scope != scope or execution.order_id != source_order_id or execution.side != "BUY":
            raise LedgerError("SELL basis contains a foreign execution")
        if execution.execution_id in unique and unique[execution.execution_id] != execution:
            raise LedgerError("Conflicting source execution")
        unique[execution.execution_id] = execution
    if sum((item.quantity for item in unique.values()), ZERO) != expected:
        raise LedgerError("Source BUY execution history is incomplete")
    with localcontext() as context:
        context.prec = 50
        unit_costs = []
        for item in unique.values():
            fee = _fees_usdt({item.fee_asset: item.fee}, fee_marks or {})
            if fee is None:
                raise LedgerError("Source fee conversion is unconfirmed")
            cost = item.quote_quantity if average is None else average * item.quantity
            unit_costs.append((cost + fee) / item.quantity)
        return (quantity * max(unit_costs) + minimum) / (quantity * (1 - maker))


@dataclass
class Lot:
    buy_execution_id: str
    buy_order_id: str
    source: str
    quantity: Decimal
    cost: Decimal
    fees: dict[str, Decimal]


@dataclass(frozen=True)
class Allocation:
    buy_execution_id: str
    sell_execution_id: str
    sell_order_id: str
    role: str
    quantity: Decimal
    cost: Decimal
    proceeds: Decimal
    fees: dict[str, Decimal]

    @property
    def gross(self) -> Decimal:
        return self.proceeds - self.cost


def _add(target: dict[str, Decimal], source: Mapping[str, Decimal]) -> None:
    for asset, value in source.items():
        target[asset] = target.get(asset, ZERO) + value


def _part(value: Decimal, quantity: Decimal, remaining: Decimal) -> Decimal:
    # Give the last allocation the exact residual, including Decimal division
    # rounding. Never allocate a fee again when rebuilding duplicated facts.
    return value if quantity == remaining else value * quantity / remaining


def _fees_usdt(fees: Mapping[str, Decimal], marks: Mapping[str, Any]) -> Decimal | None:
    total = ZERO
    for asset, fee in fees.items():
        if fee == ZERO:
            continue
        rate = Decimal("1") if asset == "USDT" else (
            number(marks[asset], f"{asset} conversion") if asset in marks else None)
        if rate is None:
            return None
        if rate <= ZERO:
            raise LedgerError("Fee conversion price must be positive")
        total += fee * rate
    return total


@dataclass
class Ledger:
    scope: Scope
    lots: list[Lot] = field(default_factory=list)
    allocations: list[Allocation] = field(default_factory=list)
    paid_fees: dict[str, Decimal] = field(default_factory=dict)
    execution_count: int = 0

    def report(self, *, mark_price: Any, position_quantity: Any,
               exchange_realized_gross: Any = None, exchange_unrealized_gross: Any = None,
               funding_usdt: Any = None, fee_marks: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Comparison only. Missing funding/conversion never becomes zero.

        Current-market fee valuations are estimates, not historical USDT NET.
        Gross comparison needs coherent cycle-scoped exchange snapshots; closed
        Bybit closedPnl must NOT be supplied here as fee/funding-free Gross.
        """
        with localcontext() as context:
            context.prec = 50
            mark = number(mark_price, "mark_price")
            position = number(position_quantity, "position_quantity")
            if mark <= ZERO or position < ZERO:
                raise LedgerError("Invalid LONG snapshot")
            quantity = sum((lot.quantity for lot in self.lots), ZERO)
            cost = sum((lot.cost for lot in self.lots), ZERO)
            realized = sum((part.gross for part in self.allocations), ZERO)
            grid = [part for part in self.allocations if part.role == "CELL_SELL"]
            grid_gross = sum((part.gross for part in grid), ZERO)
            grid_fees: dict[str, Decimal] = {}
            allocated_fees: dict[str, Decimal] = {}
            open_fees: dict[str, Decimal] = {}
            for part in self.allocations:
                _add(allocated_fees, part.fees)
            for part in grid:
                _add(grid_fees, part.fees)
            for lot in self.lots:
                _add(open_fees, lot.fees)
            conservation = {asset: self.paid_fees[asset] - allocated_fees.get(asset, ZERO)
                            - open_fees.get(asset, ZERO) for asset in self.paid_fees}
            unrealized = quantity * mark - cost
            exchange_total = None
            if exchange_realized_gross is not None and exchange_unrealized_gross is not None:
                exchange_total = number(exchange_realized_gross, "exchange_realized_gross") + number(
                    exchange_unrealized_gross, "exchange_unrealized_gross")
            marks = fee_marks or {}
            all_fees_usdt = _fees_usdt(self.paid_fees, marks)
            grid_fees_usdt = _fees_usdt(grid_fees, marks)
            funding = number(funding_usdt, "funding_usdt") if funding_usdt is not None else None
            quantity_delta = quantity - position
            gross_delta = None if exchange_total is None else realized + unrealized - exchange_total
            reconciled = quantity_delta == ZERO and gross_delta == ZERO and all(
                value == ZERO for value in conservation.values())
            return {
                "version": VERSION, "scope": self.scope.__dict__,
                "executionCount": self.execution_count,
                "status": "RECONCILED" if reconciled else (
                    "MISMATCH" if quantity_delta != ZERO or (gross_delta is not None and gross_delta != ZERO)
                    or any(conservation.values()) else "EXCHANGE_GROSS_UNCONFIRMED"),
                "openQuantity": quantity, "openCostUsdt": cost,
                "quantityDelta": quantity_delta, "feeConservationDelta": conservation,
                "virtualRealizedGrossUsdt": realized, "virtualUnrealizedGrossUsdt": unrealized,
                "grossReconciliationDeltaUsdt": gross_delta,
                "gridPairsGrossUsdt": grid_gross, "gridPairsFeesByAsset": grid_fees,
                "gridPairsNetMarketUsdt": None if grid_fees_usdt is None else grid_gross - grid_fees_usdt,
                "allCycleFeesByAsset": self.paid_fees, "openEntryFeesByAsset": open_fees,
                "fundingUsdt": funding,
                "cycleNetMarketUsdt": (exchange_total - all_fees_usdt + funding
                    if reconciled and all_fees_usdt is not None and funding is not None else None),
                "allocations": [part.__dict__ | {"grossUsdt": part.gross} for part in self.allocations],
                "openLots": [lot.__dict__ for lot in self.lots if lot.quantity],
            }


def rebuild(scope: Scope, executions: Iterable[Execution], bindings: Iterable[Binding], *,
            history_complete: bool, started_flat: bool, one_way_confirmed: bool) -> Ledger:
    """Deterministic rebuild, not incremental event-triggered order placement.

    A CELL_SELL consumes only its explicit source BUY; final exits consume FIFO
    remaining lots. Equal-time mixed-side fills need exchange ordering evidence.
    """
    if history_complete is not True or started_flat is not True:
        raise LedgerError("Complete history and confirmed flat start required")
    if one_way_confirmed is not True:
        raise LedgerError("Confirmed one-way position mode required")
    owned: dict[str, Binding] = {}
    for binding in bindings:
        if binding.scope != scope:
            raise LedgerError("Order scope mismatch")
        if binding.order_id in owned and owned[binding.order_id] != binding:
            raise LedgerError("Conflicting order binding")
        owned[binding.order_id] = binding
    for binding in owned.values():
        if binding.role in SOURCE_SELL_ROLES and (
            binding.source_buy_order_id not in owned or
            owned[binding.source_buy_order_id].role not in BUY_ROLES
        ):
            raise LedgerError("SELL source is not a proven owned BUY")
    unique: dict[str, Execution] = {}
    for execution in executions:
        if execution.scope != scope:
            raise LedgerError("Execution account/run/cycle scope mismatch")
        if execution.execution_id in unique and unique[execution.execution_id] != execution:
            raise LedgerError("Conflicting duplicate execution")
        unique[execution.execution_id] = execution
    by_time: dict[int, list[Execution]] = defaultdict(list)
    for execution in unique.values():
        by_time[execution.time_ms].append(execution)
    for group in by_time.values():
        if len({item.side for item in group}) > 1 and (
            any(item.sequence is None for item in group) or
            len({item.sequence for item in group}) != len(group)
        ):
            raise LedgerError("Ambiguous BUY/SELL execution ordering")
    ordered = sorted(unique.values(), key=lambda item: (
        item.time_ms, item.sequence if item.sequence is not None else 0, item.execution_id))
    ledger = Ledger(scope, execution_count=len(ordered))
    with localcontext() as context:
        context.prec = 50
        for execution in ordered:
            binding = owned.get(execution.order_id)
            if binding is None:
                raise LedgerError("Unowned/external execution in cycle")
            if (execution.side == "BUY") != (binding.role in BUY_ROLES):
                raise LedgerError("Execution side disagrees with order role")
            _add(ledger.paid_fees, {execution.fee_asset: execution.fee})
            if execution.side == "BUY":
                ledger.lots.append(Lot(execution.execution_id, execution.order_id, binding.role,
                    execution.quantity, execution.quote_quantity, {execution.fee_asset: execution.fee}))
                continue
            candidates = [lot for lot in ledger.lots if lot.quantity > ZERO and (
                binding.role not in SOURCE_SELL_ROLES or lot.buy_order_id == binding.source_buy_order_id)]
            if sum((lot.quantity for lot in candidates), ZERO) < execution.quantity:
                raise LedgerError("SELL exceeds available owned source inventory")
            remaining, proceeds, fee = execution.quantity, execution.quote_quantity, execution.fee
            for lot in candidates:
                quantity = min(lot.quantity, remaining)
                cost_part = _part(lot.cost, quantity, lot.quantity)
                entry_fees = {asset: _part(value, quantity, lot.quantity) for asset, value in lot.fees.items()}
                proceeds_part = _part(proceeds, quantity, remaining)
                fee_part = _part(fee, quantity, remaining)
                combined = dict(entry_fees)
                _add(combined, {execution.fee_asset: fee_part})
                ledger.allocations.append(Allocation(lot.buy_execution_id, execution.execution_id,
                    execution.order_id, binding.role, quantity, cost_part, proceeds_part, combined))
                lot.quantity -= quantity
                lot.cost -= cost_part
                for asset, amount in entry_fees.items():
                    lot.fees[asset] -= amount
                remaining -= quantity
                proceeds -= proceeds_part
                fee -= fee_part
                if remaining == ZERO:
                    break
    return ledger
