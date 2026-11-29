from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.models import TradingSignal

DECISIONS = ("BULLISH RESEARCH SIGNAL", "BEARISH RESEARCH SIGNAL",
             "CONFLICT — NO NEW SIMULATED ENTRY", "FILTERED", "NO SIGNAL")


class AggregationConfig(BaseModel):
    window: int = Field(3, ge=1, le=50, description="bars a source's signal stays valid")
    min_confirmations: int = Field(2, ge=1, description="distinct agreeing evidence families")
    min_margin: float = Field(1.0, ge=0, description="leading minus opposing family weight")
    conflict_ratio: float = Field(0.5, gt=0, le=1,
                                  description="opposing weight >= ratio x leading = conflict")
    family_weights: dict[str, float] = {"trend": 1.0, "breakout": 1.0, "mean_reversion": 1.0,
                                        "vwap": 1.0, "relative_strength": 1.0,
                                        "chart_pattern": 1.5, "candlestick": 0.5}
    trigger_sources: tuple[str, ...] = ("strategy", "chart_pattern")
    require_trigger: bool = True
    regime_filter: Literal["off", "penalize", "block"] = "penalize"
    regime_fast: int = Field(50, ge=2)
    regime_slow: int = Field(200, ge=3)
    max_atr_percentile: float = Field(0.98, gt=0, le=1)
    min_atr_percentile: float = Field(0.0, ge=0, lt=1)
    volatility_lookback: int = Field(250, ge=20)
    require_volume: bool = False
    volume_multiple: float = Field(1.2, gt=0)

    @model_validator(mode="after")
    def _check(self):
        if self.regime_fast >= self.regime_slow:
            raise ValueError("regime_fast must be shorter than regime_slow")
        if any(w < 0 for w in self.family_weights.values()):
            raise ValueError("family weights must be >= 0")
        if self.min_atr_percentile >= self.max_atr_percentile:
            raise ValueError("min_atr_percentile must be below max_atr_percentile")
        return self


class AggregatedSignal(BaseModel):
    decision: str
    signal: TradingSignal
    individual: list[TradingSignal]
    votes: dict
    filters: list[str]
