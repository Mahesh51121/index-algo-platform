"""Standard domain objects (spec section 21)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.constants import QUALITY_SCORE_DISCLAIMER
from app.core.enums import Action, Direction, Instrument, PatternStatus, Timeframe, TradeStatus


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value


class Candle(BaseModel):
    instrument: Instrument
    timeframe: Timeframe
    timestamp: datetime  # bar OPEN time
    open: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)
    low: float = Field(gt=0, allow_inf_nan=False)
    close: float = Field(gt=0, allow_inf_nan=False)
    volume: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    source: str
    is_complete: bool = True

    _tz = field_validator("timestamp")(_aware)

    @model_validator(mode="after")
    def _ohlc(self):
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be >= open, close and low")
        if self.low > min(self.open, self.close):
            raise ValueError("low must be <= open and close")
        return self


class TradingSignal(BaseModel):
    strategy_id: str
    instrument: Instrument
    timeframe: Timeframe
    action: Action
    direction: Direction
    timestamp: datetime  # CLOSE time of the completed candle that produced the signal
    reference_price: float
    entry_price: float | None = None
    initial_sl: float | None = None
    target_price: float | None = None
    targets: list[float] = []
    quality_score: float | None = Field(default=None, ge=0, le=100)
    quality_note: str = QUALITY_SCORE_DISCLAIMER
    reasons: list[str] = []
    evidence: dict[str, Any] = {}
    conflicts: list[str] = []


class DetectedPattern(BaseModel):
    pattern_id: str
    pattern_name: str
    instrument: Instrument
    timeframe: Timeframe
    start_time: datetime
    detection_time: datetime
    completion_time: datetime | None = None
    breakout_time: datetime | None = None
    end_time: datetime | None = None
    direction: Direction
    boundary_high: float
    boundary_low: float
    neckline: float | None = None
    breakout_confirmed: bool = False
    invalidation_price: float
    quality_score: float
    evidence: dict[str, Any] = {}
    lifecycle_status: PatternStatus
    history: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []  # chart overlays: {name, points:[{time, price}]}
    key: str


class PaperTrade(BaseModel):
    """Contract for the Phase 7 paper engine."""
    trade_id: str
    instrument: Instrument
    strategy_id: str
    direction: Direction
    entry_time: datetime
    entry_price: float
    initial_sl: float
    current_sl: float
    target_price: float | None = None
    exit_time: datetime | None = None
    exit_price: float | None = None
    status: TradeStatus = TradeStatus.OPEN
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
