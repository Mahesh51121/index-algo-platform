from datetime import datetime
from pydantic import BaseModel, Field

from app.core.enums import AppMode, Instrument, Timeframe


class ModeChange(BaseModel):
    mode: AppMode
    confirmation: str = Field(description="must be exactly 'SWITCH TO <MODE>'")


class StrategyConfigPatch(BaseModel):
    instrument: Instrument
    timeframe: Timeframe
    enabled: bool = True
    params: dict = {}


class Scope(BaseModel):
    instrument: Instrument
    timeframe: Timeframe
    start: datetime | None = None
    end: datetime | None = None


class DetectRequest(Scope):
    persist_last: int = Field(1, ge=1, le=100_000)


class KiteConnect(BaseModel):
    request_token: str | None = None


class KiteSync(BaseModel):
    instrument: Instrument
    timeframe: Timeframe
    days: int = Field(30, ge=1, le=2000)


class Confirm(BaseModel):
    confirmation: str
