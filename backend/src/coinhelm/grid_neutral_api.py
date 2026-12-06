from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel,Field,StrictBool,model_validator


ProtectionPct = Annotated[Decimal, Field(gt=0, lt=100, allow_inf_nan=False)]


class NeutralProtection(BaseModel):
    take_profit_pct: ProtectionPct | None = Field(default=None, alias='takeProfitPct')
    stop_loss_pct: ProtectionPct | None = Field(default=None, alias='stopLossPct')


class NeutralProtectionUpdate(NeutralProtection):
    position_take_profit_pct: ProtectionPct | None = Field(default=None, alias='positionTakeProfitPct')
    expected_average_price: Decimal | None = Field(default=None, alias='expectedAveragePrice', gt=0, allow_inf_nan=False)
    expected_signed_quantity: Decimal | None = Field(default=None, alias='expectedSignedQuantity', allow_inf_nan=False)
    take_profit_pct: ProtectionPct | None = Field(alias='takeProfitPct')
    stop_loss_pct: ProtectionPct | None = Field(alias='stopLossPct')
    run_id: UUID = Field(alias='runId')
    revision: int = Field(ge=0, strict=True)


class NeutralMarginRequest(BaseModel):
    run_id: UUID = Field(alias='runId')
    request_id: UUID = Field(alias='requestId')
    amount_usdt: Decimal = Field(alias='amountUsdt', gt=0, allow_inf_nan=False, decimal_places=4)


class NeutralStopRunsRequest(BaseModel):
    run_ids: list[UUID] = Field(alias='runIds', min_length=1)


class NeutralStopWhenFlatUpdate(BaseModel):
    run_id: UUID = Field(alias='runId')
    enabled: StrictBool


class NeutralConfig(NeutralProtection):
    symbol: str=Field(min_length=3,max_length=30)
    budget: Decimal=Field(gt=0,allow_inf_nan=False)
    leverage: Decimal=Field(ge=1,le=100,allow_inf_nan=False)
    cells_per_side: int=Field(alias='cellsPerSide',ge=1,le=20,strict=True)
    step_pct: Decimal=Field(alias='stepPct',gt=0,lt=100,allow_inf_nan=False)
    min_net_profit_usdt: Decimal | None = Field(default=None, alias='minNetProfitUsdt', ge=0, allow_inf_nan=False)
    demo_maker_fee_pct: Decimal|None=Field(default=None,alias='demoMakerFeePct',gt=0,lt=100,allow_inf_nan=False)
    demo_taker_fee_pct: Decimal|None=Field(default=None,alias='demoTakerFeePct',gt=0,lt=100,allow_inf_nan=False)
    auto_margin_enabled: StrictBool = Field(default=False,alias='autoMarginEnabled')


class ShortGridConfig(NeutralConfig):
    position_build_mode: Literal['FULL', 'GRADUAL'] = Field(default='FULL', alias='positionBuildMode')
    position_build_start: Literal['FLAT', 'SEEDED'] = Field(default='FLAT', alias='positionBuildStart')
    initial_position_cells: int | None = Field(default=None, alias='initialPositionCells', ge=1, le=40, strict=True)
    closing_strategy: Literal["POSITION_AVERAGE", "SOURCE_PAIRS_V1"] = Field(default="POSITION_AVERAGE", alias="closingStrategy")
    extra_buy_enabled: StrictBool = Field(default=False, alias='extraBuyEnabled')
    cells_per_side: None = Field(default=None, alias='cellsPerSide', exclude=True)
    buy_cells: int = Field(alias='buyCells', ge=1, le=40, strict=True)
    sell_cells: int = Field(alias='sellCells', ge=1, le=40, strict=True)
    entry_price: Decimal | None = Field(default=None, alias='entryPrice', gt=0, allow_inf_nan=False)
    take_profit_pct: ProtectionPct | None = Field(default=None, alias='takeProfitPct')
    max_cycles: int | None = Field(default=None, alias='maxCycles', ge=1, le=2147483647, strict=True)
    shift_enabled: StrictBool = Field(default=False, alias='shiftEnabled')
    sell_streak_limit: int | None = Field(default=None, alias='sellStreakLimit', ge=1, le=2147483647, strict=True)
    upside_protection_enabled: StrictBool = Field(default=False, alias='upsideProtectionEnabled')
    upside_profit_buffer_pct: Decimal = Field(default=Decimal('0'), alias='upsideProfitBufferPct', ge=0, le=100, allow_inf_nan=False)
    session_profit_protection_enabled: StrictBool = Field(default=False, alias='sessionProfitProtectionEnabled')
    session_profit_activation_risk_pct: Decimal = Field(default=Decimal('20'), alias='sessionProfitActivationRiskPct', gt=0, allow_inf_nan=False)
    session_profit_retain_peak_pct: Decimal = Field(default=Decimal('50'), alias='sessionProfitRetainPeakPct', ge=0, le=100, allow_inf_nan=False)
    session_profit_max_giveback_risk_pct: Decimal = Field(default=Decimal('20'), alias='sessionProfitMaxGivebackRiskPct', gt=0, allow_inf_nan=False)
    session_enough_profit_usdt: Decimal | None = Field(default=None, alias='sessionEnoughProfitUsdt', gt=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def session_requires_stop_loss(self):
        from .grid_position_build import starting_cells
        starting_cells(self.model_dump(by_alias=True), self.buy_cells)
        if self.position_build_mode=='GRADUAL' and self.position_build_start=='FLAT' and self.entry_price is not None:
            raise ValueError('Leave the first entry price empty when starting without a position.')
        if self.closing_strategy == 'SOURCE_PAIRS_V1' and self.shift_enabled:
            raise ValueError('Price shifts toward the average entry price are unavailable in Source pairs mode.')
        if self.session_profit_protection_enabled and self.stop_loss_pct is None:
            raise ValueError('To protect session profits, enable Stop Loss.')
        return self


class ShortStreakUpdate(BaseModel):
    run_id: UUID = Field(alias='runId')
    limit: int | None = Field(ge=1, le=2147483647, strict=True)


class ShortProfitExitUpdate(BaseModel):
    run_id: UUID = Field(alias='runId')
    enabled: StrictBool
    buffer_pct: Decimal = Field(alias='bufferPct', ge=0, le=100, allow_inf_nan=False)
