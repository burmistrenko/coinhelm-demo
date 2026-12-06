from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from uuid import uuid4

from pydantic import BaseModel, Field, PrivateAttr, StringConstraints, model_validator


ThemeName = Literal["crypto-man", "crypto-girl", "tokyo-night", "quiet-luxury"]


class GridExtraBuyQuoteRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=30)
    count: int = Field(ge=1, strict=True)
    cycle_generation: UUID = Field(alias='cycleGeneration')


class GridExtraBuyApplyRequest(BaseModel):
    batch_id: UUID = Field(alias='batchId')


class GridLifebuoyQuoteRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=30)
    cycle_generation: UUID = Field(alias='cycleGeneration')
    quantity: Decimal = Field(gt=0, allow_inf_nan=False)
    use_existing_margin: bool = Field(default=False, strict=True, alias='useExistingMargin')
    buy_price: Decimal = Field(gt=0, allow_inf_nan=False, alias='buyPrice')
    sell_price: Decimal = Field(gt=0, allow_inf_nan=False, alias='sellPrice')
    minimum_net: Decimal = Field(ge=0, allow_inf_nan=False, alias='minimumNet')
    max_capital_usdt: Decimal = Field(gt=0, allow_inf_nan=False, alias='maxCapitalUsdt')

    @model_validator(mode='after')
    def increasing_prices(self):
        if self.sell_price <= self.buy_price:
            raise ValueError('The sale price must be higher than the purchase price.')
        return self


class GridLifebuoyActionRequest(BaseModel):
    session_id: UUID = Field(alias='sessionId')


EmailAddress = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        pattern=r"^[^@\s]+@[^@\s]+$",
        min_length=3,
        max_length=320,
    ),
]


class LoginRequest(BaseModel):
    email: EmailAddress
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(alias="currentPassword")
    new_password: str = Field(alias="newPassword")
    confirm_password: str = Field(alias="confirmPassword")


class PreferenceUpdateRequest(BaseModel):
    theme: ThemeName


class CreateUserRequest(BaseModel):
    email: EmailAddress
    password: str


class ExchangeConnectionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    exchange: Literal["BYBIT", "BINANCE"]
    trading_mode: Literal["DEMO", "LIVE"] = Field(alias="tradingMode")
    api_key: str = Field(default="", alias="apiKey")
    api_secret: str = Field(default="", alias="apiSecret")
    margin_mode: Literal[
        "ISOLATED_MARGIN", "REGULAR_MARGIN", "PORTFOLIO_MARGIN",
    ] | None = Field(default=None, alias="marginMode")

    model_config = {"populate_by_name": True}


class LiveTradingUpdateRequest(BaseModel):
    enabled: bool


class BinanceMarginUpdateRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=50)
    margin_mode: Literal['ISOLATED_MARGIN'] = Field(alias='marginMode')

    model_config = {'populate_by_name': True}


class ModuleExchangeAccountRequest(BaseModel):
    account_id: UUID = Field(alias="accountId")

    model_config = {"populate_by_name": True}


class AiConnectionRequest(BaseModel):
    base_url: str = Field(alias="baseUrl")
    api_key: str = Field(default="", alias="apiKey")
    model_id: str = Field(alias="modelId")
    decision_timeout_sec: int | None = Field(default=None, alias="decisionTimeoutSec", ge=1)
    max_output_tokens: int | None = Field(default=None, alias="maxOutputTokens", ge=1)
    reasoning_effort: Literal["low", "medium", "high"] | None = Field(default=None, alias="reasoningEffort")

    model_config = {"populate_by_name": True}


class TradeCalculationRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=30)
    direction: Literal["LONG", "SHORT"]
    order_kind: Literal["MARKET", "LIMIT"] = Field(alias="orderKind")
    entry_price: Decimal | None = Field(default=None, alias="entryPrice", gt=0)
    take_profit: Decimal | None = Field(default=None, alias="takeProfit", gt=0)
    stop_loss: Decimal | None = Field(default=None, alias="stopLoss", gt=0)
    take_profit_pct: Decimal | None = Field(default=None, alias="takeProfitPct", gt=0)
    stop_loss_pct: Decimal | None = Field(default=None, alias="stopLossPct", ge=0)
    margin_usdt: Decimal = Field(alias="marginUsdt", gt=0)
    leverage: Decimal = Field(gt=0)
    funding_hours: int = Field(default=8, alias="fundingHours", ge=0, le=720)
    demo_maker_fee_pct: Decimal | None = Field(
        default=None, alias="demoMakerFeePct", ge=0, le=100,
    )
    demo_taker_fee_pct: Decimal | None = Field(
        default=None, alias="demoTakerFeePct", ge=0, le=100,
    )

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def validate_protection_inputs(self):
        percent_any = self.take_profit_pct is not None or self.stop_loss_pct is not None
        absolute_any = self.take_profit is not None or self.stop_loss is not None
        percent_pair = self.take_profit_pct is not None and self.stop_loss_pct is not None
        absolute_pair = self.take_profit is not None and self.stop_loss is not None
        if percent_pair and not absolute_any:
            return self
        if absolute_pair and not percent_any:
            return self
        raise ValueError(
            "Provide either Take Profit / Stop Loss percentages or both absolute prices"
        )


class TradePlacementRequest(BaseModel):
    request_id: UUID = Field(alias="requestId")
    inputs: TradeCalculationRequest

    model_config = {"populate_by_name": True}


class CalculatorPositionCloseRequest(BaseModel):
    order_id: UUID = Field(alias="orderId")

    model_config = {"populate_by_name": True}


class GridSymbolRequest(BaseModel):
    entry_price: Decimal | None = Field(default=None, alias="entryPrice", gt=0, allow_inf_nan=False)
    sell_strategy: Literal["POSITION_AVERAGE", "SOURCE_PAIRS_V1"] = Field(default="POSITION_AVERAGE", alias="sellStrategy")
    symbol: str = Field(min_length=3, max_length=30)
    enabled: bool = True
    investment_usdt: Decimal = Field(default=Decimal("0"), alias="investmentUsdt", ge=0)
    stop_loss_pct: Decimal | None = Field(default=None, alias="stopLossPct", gt=0)

    model_config = {"populate_by_name": True}


class GridAutomationSettings(BaseModel):
    shift: bool = Field(default=False, strict=True)
    extra_sell: bool = Field(default=False, strict=True)


class MultiGridConfigRequest(BaseModel):
    position_build_mode: Literal['FULL', 'GRADUAL'] = Field(default='FULL', alias='positionBuildMode')
    position_build_start: Literal['FLAT', 'SEEDED'] = Field(default='FLAT', alias='positionBuildStart')
    initial_position_cells: int | None = Field(default=None, alias='initialPositionCells', ge=1, le=40, strict=True)
    symbols: list[GridSymbolRequest] = Field(min_length=1, max_length=12)
    investment_mode: Literal["ALL", "PER_SYMBOL"] = Field(default="PER_SYMBOL", alias="investmentMode")
    shared_investment_usdt: Decimal = Field(default=Decimal("0"), alias="sharedInvestmentUsdt", ge=0)
    leverage: Decimal = Field(default=Decimal("10"), ge=1, le=100)
    grid_count: int = Field(default=8, alias="gridCount", ge=4, le=40)
    step_pct: Decimal | None = Field(default=None, alias="stepPct", gt=0, lt=100)
    # money that goes straight into the position margin after entry and
    # never enlarges the entry or the cells (the budget split scales the position with the budget).
    margin_buffer_usdt: Decimal = Field(default=Decimal("0"), alias="marginBufferUsdt", ge=0, allow_inf_nan=False)
    buy_cells: int | None = Field(default=None, alias="buyCells", ge=1, le=40, strict=True)
    sell_cells: int | None = Field(default=None, alias="sellCells", ge=1, le=40, strict=True)
    take_profit_pct: Decimal | None = Field(default=None, alias="takeProfitPct", gt=0, lt=100)
    max_cycles: int | None = Field(default=None, alias="maxCycles", ge=1, le=2147483647, strict=True)
    range_mode: Literal["AUTO", "MANUAL"] = Field(default="AUTO", alias="rangeMode")
    range_pct: Decimal | None = Field(default=None, alias="rangePct", gt=0)
    min_net_profit_usdt: Decimal = Field(default=Decimal("0.10"), alias="minNetProfitUsdt", ge=0)
    take_profit_buffer_pct: Decimal = Field(default=Decimal("0.10"), alias="takeProfitBufferPct", ge=0)
    stop_loss_enabled: bool = Field(default=False, alias="stopLossEnabled")
    stop_loss_mode: Literal["ALL", "PER_SYMBOL"] = Field(default="ALL", alias="stopLossMode")
    stop_loss_pct: Decimal | None = Field(default=None, alias="stopLossPct", gt=0)
    demo_maker_fee_pct: Decimal | None = Field(default=None, alias="demoMakerFeePct", ge=0, lt=100)
    demo_taker_fee_pct: Decimal | None = Field(default=None, alias="demoTakerFeePct", ge=0, lt=100)
    auto_margin_enabled: bool = Field(default=False, alias="autoMarginEnabled")
    automation_controls: GridAutomationSettings = Field(default_factory=GridAutomationSettings, alias="automationControls")
    buy_streak_limit: int | None = Field(default=None, alias="buyStreakLimit", gt=0, le=2147483647, strict=True)
    downside_protection_enabled: bool = Field(default=False, alias="downsideProtectionEnabled")
    downside_profit_buffer_pct: Decimal = Field(default=Decimal("0"), alias="downsideProfitBufferPct", ge=0, le=100)
    session_profit_protection_enabled: bool = Field(default=False, alias="sessionProfitProtectionEnabled")
    session_profit_activation_risk_pct: Decimal = Field(default=Decimal("20"), alias="sessionProfitActivationRiskPct", gt=0)
    session_profit_retain_peak_pct: Decimal = Field(default=Decimal("50"), alias="sessionProfitRetainPeakPct", ge=0, le=100)
    session_profit_max_giveback_risk_pct: Decimal = Field(default=Decimal("20"), alias="sessionProfitMaxGivebackRiskPct", ge=0)
    session_enough_profit_usdt: Decimal | None = Field(default=None, alias="sessionEnoughProfitUsdt", gt=0)

    # Internal compatibility flag; the public form cannot select an extra TP lot.
    _reserve_allocation_policy: str = PrivateAttr(default="PROGRESSIVE_WINDOW_V1")
    _initial_close_policy: str = PrivateAttr(default="INITIAL_ENTRY_LADDER_V1")
    _pair_close_policy: str = PrivateAttr(default="ACTUAL_SOURCE_STEP_V1")
    _tp_cell_included: bool = PrivateAttr(default=True)
    _tp_reference_policy: str = PrivateAttr(default="LAST_CLOSING_ORDER_V1")
    _budget_allocation_policy: str = PrivateAttr(default="BALANCED_SIDES_V1")

    @model_validator(mode="after")
    def complete_explicit_geometry(self):
        if self.position_build_mode == 'GRADUAL':
            if self.step_pct is None or self.sell_cells is None:
                raise ValueError('Specify an explicit step and cell counts for gradual building.')
            from .grid_position_build import starting_cells
            starting_cells(self.model_dump(by_alias=True), self.sell_cells)
            if self.position_build_start=='FLAT' and any(row.entry_price is not None for row in self.symbols if row.enabled):
                raise ValueError('Leave the first entry price empty when starting without a position.')
        values = (self.step_pct, self.buy_cells, self.sell_cells)
        if any(value is not None for value in values) and not all(value is not None for value in values):
            raise ValueError("Enter the step %, number of BUY orders and number of SELL orders. Blank TP means a 0.5% offset beyond the last closing order.")
        return self

    model_config = {"populate_by_name": True}


class MultiGridEnvelope(BaseModel):
    config: MultiGridConfigRequest


class GridSymbolActionRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=30)


class GridKeepRequest(GridSymbolActionRequest):
    policy_revision: int | None = Field(default=None, alias='policyRevision', ge=0, strict=True)
    request_id: UUID | None = Field(default=None, alias='requestId')
    run_id: UUID | None = Field(default=None, alias='runId')
    cycle_generation: UUID | None = Field(default=None, alias='cycleGeneration')

    model_config = {"populate_by_name": True, "extra": "forbid"}


class GridCyclePolicyTarget(BaseModel):
    symbol: str = Field(min_length=3, max_length=30)
    cycle_generation: UUID = Field(alias='cycleGeneration')
    policy_revision: int = Field(alias='policyRevision', ge=0, strict=True)

    @model_validator(mode='after')
    def normalized_symbol(self):
        self.symbol = self.symbol.strip().upper()
        return self


class GridStopRequest(BaseModel):
    request_id: UUID = Field(alias='requestId')
    run_id: UUID = Field(alias='runId')
    targets: list[GridCyclePolicyTarget] | None = Field(default=None, min_length=1)

    @model_validator(mode='after')
    def unique_targets(self):
        if self.targets and len({row.symbol for row in self.targets}) != len(self.targets):
            raise ValueError('Stop targets require unique symbols')
        return self

    model_config = {"populate_by_name": True, "extra": "forbid"}


class GridCyclePolicyRequest(BaseModel):
    stop_after_cycle: bool = Field(alias="stopAfterCycle")
    symbol: str | None = Field(default=None, min_length=3, max_length=30)
    request_id: UUID | None = Field(default=None, alias='requestId')
    run_id: UUID | None = Field(default=None, alias='runId')
    targets: list[GridCyclePolicyTarget] | None = Field(default=None, min_length=1, max_length=12)

    @model_validator(mode='after')
    def recovery_identity(self):
        if (self.request_id is None) != (self.run_id is None):
            raise ValueError('requestId and runId must be supplied together')
        if self.targets and (not self.request_id or len({row.symbol for row in self.targets}) != len(self.targets)):
            raise ValueError('Cycle targets require a request identity and unique symbols')
        return self

    model_config = {"populate_by_name": True}


class GridBuyPolicyRequest(GridSymbolActionRequest):
    buy_paused: bool = Field(alias="buyPaused")
    cycle_generation: UUID = Field(alias="cycleGeneration")
    policy_revision: int = Field(alias="policyRevision", ge=0, strict=True)
    model_config = {"populate_by_name": True}


class GridAutoMarginPolicyRequest(GridSymbolActionRequest):
    """Auto-margin ON/OFF setting save. Without requestId/runId it is the unchanged legacy body.

    Demo only: requestId + runId bind exactly one configuration save to the reviewed
    account/run/coin/generation/base revision/value. With an identity, `enabled` must be a JSON
    boolean (no coercion of strings/numbers)."""
    enabled: bool
    cycle_generation: UUID = Field(alias="cycleGeneration")
    policy_revision: int = Field(alias="policyRevision", ge=0, strict=True)
    request_id: UUID | None = Field(default=None, alias='requestId')
    run_id: UUID | None = Field(default=None, alias='runId')
    model_config = {"populate_by_name": True}

    @model_validator(mode='before')
    @classmethod
    def identified_enabled_is_boolean(cls, data):
        if isinstance(data, dict):
            identified = data.get('requestId', data.get('request_id')) is not None
            if identified and not isinstance(data.get('enabled'), bool):
                raise ValueError('enabled must be a boolean')
        return data

    @model_validator(mode='after')
    def recovery_identity(self):
        if (self.request_id is None) != (self.run_id is None):
            raise ValueError('requestId and runId must be supplied together')
        return self


class GridDownsidePolicyRequest(GridSymbolActionRequest):
    """Downside-protection ON/OFF + profit-buffer save. Without requestId/runId it is the unchanged legacy body.

    Demo only: requestId + runId bind exactly one configuration save to the reviewed
    account/run/coin/generation/base revision/value/EXACT buffer. With an identity, `enabled` must be a JSON
    boolean and `profitBufferPct` an exact decimal STRING (dot, no exponent, no sign; never a JSON number, so
    the intent is never float-rounded). The accepted range 0..100 is unchanged."""
    enabled: bool
    profit_buffer_pct: Decimal = Field(default=Decimal("0"), alias="profitBufferPct", ge=0, le=100)
    cycle_generation: UUID = Field(alias="cycleGeneration")
    policy_revision: int = Field(alias="policyRevision", ge=0, strict=True)
    request_id: UUID | None = Field(default=None, alias='requestId')
    run_id: UUID | None = Field(default=None, alias='runId')
    model_config = {"populate_by_name": True}

    @model_validator(mode='before')
    @classmethod
    def identified_values_are_exact(cls, data):
        if isinstance(data, dict):
            identified = data.get('requestId', data.get('request_id')) is not None
            if identified:
                if not isinstance(data.get('enabled'), bool):
                    raise ValueError('enabled must be a boolean')
                buffer = data.get('profitBufferPct', data.get('profit_buffer_pct'))
                if not isinstance(buffer, str) or len(buffer) > 64 or not _EXACT_DECIMAL_TEXT.fullmatch(buffer):
                    raise ValueError('profitBufferPct must be an exact decimal string')
        return data

    @model_validator(mode='wrap')
    @classmethod
    def identified_buffer_is_preserved(cls, data, handler):
        # Fail closed if the validated Decimal is not exactly the submitted text (never an altered intent).
        model = handler(data)
        if model.request_id is not None and isinstance(data, dict):
            from .grid_setting_policy_requests import canonical_decimal_text
            raw = data.get('profitBufferPct', data.get('profit_buffer_pct'))
            if canonical_decimal_text(raw) != canonical_decimal_text(model.profit_buffer_pct):
                raise ValueError('profitBufferPct must be preserved exactly')
        return model

    @model_validator(mode='after')
    def recovery_identity(self):
        if (self.request_id is None) != (self.run_id is None):
            raise ValueError('requestId and runId must be supplied together')
        return self


# exact decimal text of an identified downside buffer (same pattern as the shared identity core).
_EXACT_DECIMAL_TEXT = re.compile(r'\d+(\.\d+)?')


class DashboardOrderCancelRequest(BaseModel):
    account_id: UUID = Field(alias="accountId")
    order_id: str = Field(alias="orderId", min_length=1, max_length=100)
    symbol: str = Field(min_length=3, max_length=30)

    model_config = {"populate_by_name": True}


class GridAddSymbolRequest(GridSymbolActionRequest):
    investment_usdt: Decimal = Field(alias="investmentUsdt", gt=0)


class GridPositionQuoteRequest(GridSymbolActionRequest):
    action: Literal["MARGIN", "PROTECTION", "PROTECTION_SUGGESTION", "CLOSE"]
    amount_usdt: Decimal | None = Field(default=None, alias="amountUsdt", gt=0)
    take_profit: Decimal | None = Field(default=None, alias="takeProfit", gt=0)
    stop_loss: Decimal | None = Field(default=None, alias="stopLoss", ge=0)


class GridProtectionReviewed(BaseModel):
    """native TP/SL the user reviewed in the quote (exact strings, '' = none)."""
    take_profit: str = Field(alias="takeProfit", max_length=64)
    stop_loss: str = Field(alias="stopLoss", max_length=64)

    model_config = {"populate_by_name": True, "extra": "forbid"}


class GridProtectionUpdateRequest(GridPositionQuoteRequest):
    """UPDATE_PROTECTION payload. Without requestId it is the unchanged legacy body.

    Demo only: requestId binds exactly one command to the reviewed
    account/run/symbol/generation, changed TP/SL and reviewed current TP/SL.
    """
    request_id: UUID | None = Field(default=None, alias="requestId")
    run_id: UUID | None = Field(default=None, alias="runId")
    cycle_generation: UUID | None = Field(default=None, alias="cycleGeneration")
    reviewed_current: GridProtectionReviewed | None = Field(default=None, alias="reviewedCurrent")

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def protection_identity(self):
        if self.request_id is None and any(
            value is not None for value in (self.run_id, self.cycle_generation, self.reviewed_current)
        ):
            raise ValueError("Protection context requires a request identity")
        return self


class GridMarginAddRequest(GridPositionQuoteRequest):
    """ADD_MARGIN payload. Without requestId it is the unchanged legacy body.

    Demo only: requestId binds exactly one ADD_MARGIN command to the reviewed
    account/run/symbol/generation and the EXACT reviewed quote amount text (reviewedAmountUsdt).
    """
    request_id: UUID | None = Field(default=None, alias="requestId")
    run_id: UUID | None = Field(default=None, alias="runId")
    cycle_generation: UUID | None = Field(default=None, alias="cycleGeneration")
    reviewed_amount_usdt: str | None = Field(default=None, alias="reviewedAmountUsdt", max_length=64)

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def margin_identity(self):
        if self.request_id is None and any(
            value is not None for value in (self.run_id, self.cycle_generation, self.reviewed_amount_usdt)
        ):
            raise ValueError("Margin context requires a request identity")
        return self


class MarketNewsRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=12)


class GridOpportunityRequest(BaseModel):
    symbols: list[str] = Field(min_length=1,max_length=4)
    steps_percent: list[Decimal] = Field(default=[Decimal(x) for x in ("0.20","0.30","0.50","0.75","1.00")],alias="stepsPercent",min_length=1,max_length=10)
    end_ms: int | None = Field(default=None,alias="endTime")


class MarketVolatilityRequest(BaseModel):
    period: Literal["24h", "30d"] = "24h"
    universe: Literal["all", "age_liquidity"] = "all"
    significant_move_threshold: Decimal = Field(default=Decimal("0.5"), alias="significantMoveThreshold", gt=0, allow_inf_nan=False)
    look_ahead_hours: int = Field(default=3, alias="lookAheadHours", ge=1)
    trend_efficiency_threshold: Decimal = Field(default=Decimal("0.40"), alias="trendEfficiencyThreshold", ge=0, le=1, allow_inf_nan=False)
    min_age_days: int = Field(default=365, alias="minAgeDays", ge=0)
    min_quote_volume_24h: Decimal = Field(default=Decimal("100000000"), alias="minQuoteVolume24h", ge=0, allow_inf_nan=False)


class GridMarketStudyRequest(BaseModel):
    request_id: UUID = Field(default_factory=uuid4, alias="requestId")
    symbol: str = Field(min_length=3, max_length=30, pattern=r"^[A-Z0-9]+$")
    margin_usdt: Decimal = Field(alias="marginUsdt", gt=0)
    leverage: Decimal = Field(ge=1, le=100)
    minimum_net_usdt: Decimal = Field(alias="minimumNetUsdt", ge=0)
    history_days: Literal[1, 7, 30] = Field(default=7, alias="historyDays")
    movement_hours: Literal[4, 24] = Field(default=24, alias="movementHours")
    coverage_percentile: int = Field(default=90, alias="coveragePercentile", ge=50, le=100)
    demo_maker_fee_pct: Decimal | None = Field(default=None, alias="demoMakerFeePct", ge=0, lt=100)
    demo_taker_fee_pct: Decimal | None = Field(default=None, alias="demoTakerFeePct", ge=0, lt=100)

    model_config = {"populate_by_name": True}


class GridBuyStreakPolicyRequest(GridSymbolActionRequest):
    """BUY-streak limit save. Without requestId/runId it is the unchanged legacy body (limit may be omitted =
    null = OFF; strict integer 1..2147483647, bool/float/string refused).

    Demo only: requestId + runId (always together) bind exactly one configuration save to the
    reviewed account/run/coin/generation/base `revision`/limit. With an identity the `limit` key is REQUIRED
    (explicit null = OFF; a missing key is not an intent). Same strict integer range; no coercion/rounding."""
    limit: int | None = Field(default=None, gt=0, le=2147483647, strict=True)
    cycle_generation: UUID = Field(alias="cycleGeneration")
    revision: int = Field(ge=0, strict=True)
    request_id: UUID | None = Field(default=None, alias='requestId')
    run_id: UUID | None = Field(default=None, alias='runId')
    model_config = {"populate_by_name": True}

    @model_validator(mode='before')
    @classmethod
    def identified_limit_is_explicit(cls, data):
        if isinstance(data, dict):
            identified = data.get('requestId', data.get('request_id')) is not None
            if identified and 'limit' not in data:
                raise ValueError('limit must be supplied explicitly (null = OFF)')
        return data

    @model_validator(mode='after')
    def recovery_identity(self):
        if (self.request_id is None) != (self.run_id is None):
            raise ValueError('requestId and runId must be supplied together')
        return self
