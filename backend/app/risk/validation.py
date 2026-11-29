"""Pre-entry risk checks shared by backtesting and paper trading."""
from typing import Literal

from pydantic import BaseModel, Field

from app.risk.position import SizingConfig
from app.risk.stop_loss import StopConfig
from app.risk.targets import TargetConfig
from app.risk.trailing import TrailConfig


class EntryConfig(BaseModel):
    """Execution assumptions (see docs/LLD.md, 'Entry methods')."""
    method: Literal["next_open", "reference", "breakout", "pullback", "confirmation"] = \
        "next_open"
    reference_offset_atr: float = Field(0.0, ge=0)
    breakout_buffer_atr: float = Field(0.05, ge=0)
    pullback_atr: float = Field(0.5, gt=0)
    valid_bars: int = Field(3, ge=1)


class RiskLimits(BaseModel):
    max_open_positions: int = Field(1, ge=1)
    max_trades_per_day: int = Field(5, ge=1)
    daily_loss_limit_pct: float = Field(0.03, gt=0, le=1)
    entry_cutoff_minutes: int = Field(30, ge=0, description="no new intraday entries this close "
                                                             "to the session end")
    allow_long: bool = True
    allow_short: bool = True


class RiskConfig(BaseModel):
    entry: EntryConfig = EntryConfig()
    stop: StopConfig = StopConfig()
    targets: TargetConfig = TargetConfig()
    trailing: TrailConfig = TrailConfig()
    sizing: SizingConfig = SizingConfig()
    limits: RiskLimits = RiskLimits()


def pre_trade_checks(direction: int, *, limits: RiskLimits, open_positions: int,
                     trades_today: int, day_pnl: float, day_start_equity: float,
                     minutes_to_close: float | None) -> list[str]:
    reasons = []
    if direction > 0 and not limits.allow_long:
        reasons.append("long entries disabled")
    if direction < 0 and not limits.allow_short:
        reasons.append("short entries disabled")
    if open_positions >= limits.max_open_positions:
        reasons.append("maximum open positions reached")
    if trades_today >= limits.max_trades_per_day:
        reasons.append("maximum trades per day reached")
    if day_pnl <= -limits.daily_loss_limit_pct * day_start_equity:
        reasons.append("daily loss limit reached")
    if minutes_to_close is not None and minutes_to_close < limits.entry_cutoff_minutes:
        reasons.append("inside the intraday entry cut-off")
    return reasons
