"""Dynamic trailing stop. Invariants: LONG stop never decreases, SHORT stop never increases.

update() runs at the CLOSE of a completed bar using values up to that bar; the new level
applies from the next bar. Candidates at or beyond the current close are ignored (a stop
cannot be placed on the wrong side of price).
"""
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

Method = Literal["atr", "ema", "supertrend", "swing", "chandelier", "breakeven"]


class TrailConfig(BaseModel):
    methods: list[Method] = ["breakeven", "chandelier"]
    atr_multiple: float = Field(2.5, gt=0)
    ema_period: int = Field(21, ge=2)
    swing_lookback: int = Field(5, ge=2)
    chandelier_multiple: float = Field(3.0, gt=0)
    breakeven_trigger_r: float = Field(1.0, gt=0)
    breakeven_offset_r: float = Field(0.0, ge=0)
    activate_after_r: float = Field(0.0, ge=0)
    buffer_atr: float = Field(0.0, ge=0)


@dataclass
class TrailState:
    direction: int
    entry: float
    initial: float
    current: float
    best: float          # highest high (LONG) / lowest low (SHORT) since entry
    history: list = field(default_factory=list)

    @property
    def risk(self) -> float:
        return abs(self.entry - self.initial)


@dataclass
class BarInputs:
    high: float
    low: float
    close: float
    atr: float
    ema: float = np.nan
    supertrend: float = np.nan
    supertrend_dir: float = 0.0
    swing_low: float = np.nan
    swing_high: float = np.nan


def update(state: TrailState, bar: BarInputs, cfg: TrailConfig) -> tuple[float, str] | None:
    """Returns (new_stop, method) if the stop tightened, else None."""
    d = state.direction
    state.best = max(state.best, bar.high) if d > 0 else min(state.best, bar.low)
    progress_r = d * (state.best - state.entry) / state.risk if state.risk else 0.0
    buffer = cfg.buffer_atr * bar.atr if np.isfinite(bar.atr) else 0.0
    cands: dict[str, float] = {}
    if "breakeven" in cfg.methods and progress_r >= cfg.breakeven_trigger_r:
        cands["breakeven"] = state.entry + d * cfg.breakeven_offset_r * state.risk
    if progress_r >= cfg.activate_after_r and np.isfinite(bar.atr):
        if "atr" in cfg.methods:
            cands["atr"] = bar.close - d * cfg.atr_multiple * bar.atr
        if "chandelier" in cfg.methods:
            cands["chandelier"] = state.best - d * cfg.chandelier_multiple * bar.atr
        if "ema" in cfg.methods and np.isfinite(bar.ema):
            cands["ema"] = bar.ema - d * buffer
        if "supertrend" in cfg.methods and np.isfinite(bar.supertrend) and \
                bar.supertrend_dir == d:
            cands["supertrend"] = bar.supertrend - d * buffer
        swing = bar.swing_low if d > 0 else bar.swing_high
        if "swing" in cfg.methods and np.isfinite(swing):
            cands["swing"] = swing - d * buffer
    valid = {k: v for k, v in cands.items() if d * (bar.close - v) > 0}
    if not valid:
        return None
    method = max(valid, key=lambda k: d * valid[k])
    best = valid[method]
    if d * (best - state.current) <= 1e-9:
        return None  # never loosen
    previous, state.current = state.current, float(best)
    state.history.append({"previous": previous, "new": state.current, "method": method})
    return state.current, method
