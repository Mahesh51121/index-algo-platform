"""Initial stop-loss. Signs: direction +1 = LONG, -1 = SHORT."""
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator


class StopConfig(BaseModel):
    method: Literal["atr", "swing", "strategy", "supertrend", "combined"] = "combined"
    atr_multiple: float = Field(2.0, gt=0, description="k in Entry -/+ k x ATR")
    swing_lookback: int = Field(10, ge=2)
    buffer_atr: float = Field(0.1, ge=0)
    buffer_points: float = Field(0.0, ge=0)
    min_risk_atr: float = Field(0.25, ge=0)
    max_risk_atr: float = Field(6.0, gt=0)
    max_risk_pct: float = Field(0.05, gt=0, le=0.5)
    fallback_to_atr: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.min_risk_atr >= self.max_risk_atr:
            raise ValueError("min_risk_atr must be below max_risk_atr")
        return self


@dataclass
class StopResult:
    price: float | None
    method: str
    candidates: dict = field(default_factory=dict)
    rejected: str | None = None


def _finite(x):
    return x is not None and np.isfinite(x)


def initial_stop(direction: int, entry: float, cfg: StopConfig, *, atr: float,
                 swing_low: float | None = None, swing_high: float | None = None,
                 strategy_stop: float | None = None, supertrend: float | None = None
                 ) -> StopResult:
    if direction not in (1, -1):
        raise ValueError("direction must be +1 or -1")
    if not (_finite(entry) and entry > 0 and _finite(atr) and atr > 0):
        return StopResult(None, cfg.method, rejected="entry or ATR unavailable")
    d, buffer = direction, cfg.buffer_atr * atr + cfg.buffer_points
    swing = swing_low if d > 0 else swing_high
    cands = {"atr": entry - d * cfg.atr_multiple * atr}
    if _finite(swing):
        cands["swing"] = swing - d * buffer
    if _finite(strategy_stop):
        cands["strategy"] = strategy_stop - d * buffer
    if _finite(supertrend):
        cands["supertrend"] = supertrend - d * buffer
    if cfg.method == "combined":
        # LONG: max(swing low - buffer, entry - k*ATR); SHORT: min(swing high + buffer, entry + k*ATR)
        options = [cands["atr"]] + ([cands["swing"]] if "swing" in cands else [])
        price, used = (max(options) if d > 0 else min(options)), "combined"
    elif cfg.method in cands:
        price, used = cands[cfg.method], cfg.method
    elif cfg.fallback_to_atr:
        price, used = cands["atr"], f"atr (fallback: no {cfg.method} level)"
    else:
        return StopResult(None, cfg.method, cands, f"no {cfg.method} level available")
    rounded = {k: round(float(v), 4) for k, v in cands.items()}
    risk = d * (entry - price)
    if risk <= 0:
        return StopResult(None, used, rounded, "stop is on the wrong side of entry")
    if risk < cfg.min_risk_atr * atr:
        return StopResult(None, used, rounded, f"risk {risk:.2f} below {cfg.min_risk_atr} ATR")
    if risk > cfg.max_risk_atr * atr:
        return StopResult(None, used, rounded, f"risk {risk:.2f} above {cfg.max_risk_atr} ATR")
    if risk > cfg.max_risk_pct * entry:
        return StopResult(None, used, rounded, f"risk above {cfg.max_risk_pct:.1%} of price")
    return StopResult(float(price), used, rounded)
