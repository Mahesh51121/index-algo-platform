"""Candlestick detectors on completed candles.

Bullish rules are written once; each bearish twin runs the same rule on price-reflected
candles (open/close negated, high and low swapped). A detection at bar t uses bars <= t and
its trend context uses only bars BEFORE the pattern's first candle.
"""
from dataclasses import dataclass, fields

import numpy as np
import pandas as pd

from app.core.enums import Direction
from app.indicators.volatility import atr as atr_fn


@dataclass(frozen=True)
class CandleConfig:
    atr_period: int = 14
    trend_lookback: int = 10        # bars used for the prior-trend test
    trend_min_atr: float = 1.0      # prior move must be >= this many ATRs
    min_range_atr: float = 0.3      # ignore candles smaller than this
    doji_body_max: float = 0.1      # body / range
    small_body_max: float = 0.35    # body / range
    long_body_atr: float = 0.6      # body >= this many ATRs
    hammer_wick_body: float = 2.0   # long wick >= this x body
    hammer_other_wick_max: float = 0.15   # other wick / range
    doji_long_wick_min: float = 0.65      # dragonfly/gravestone long wick / range
    doji_other_wick_max: float = 0.1
    engulf_tolerance_atr: float = 0.02    # open-equals-close tolerance (indices open ~ prev close)
    piercing_min_penetration: float = 0.5  # fraction of the first body recovered
    soldier_wick_max: float = 0.3   # upper wick / range for each soldier
    star_body_max: float = 0.5      # star body / first body
    require_trend: bool = True

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if not isinstance(value, bool) and value < 0:
                raise ValueError(f"invalid candlestick config {f.name}")
        if self.atr_period < 1 or self.trend_lookback < 1:
            raise ValueError("periods must be >= 1")


class _Bars:
    def __init__(self, o, h, l, c, atr):
        self.o, self.h, self.l, self.c, self.atr = o, h, l, c, atr
        self.range = h - l
        self.body = np.abs(c - o)
        self.top, self.bottom = np.maximum(o, c), np.minimum(o, c)
        self.upper, self.lower = h - self.top, self.bottom - l
        self.bull, self.bear = c > o, c < o

    def shift(self, arr, k):
        out = np.full(len(arr), np.nan if arr.dtype.kind == "f" else False, dtype=arr.dtype)
        if k < len(arr):
            out[k:] = arr[:len(arr) - k]
        return out

    def reflected(self) -> "_Bars":
        return _Bars(-self.o, -self.l, -self.h, -self.c, self.atr)


def _prior_down(b: _Bars, first_offset: int, cfg: CandleConfig) -> np.ndarray:
    """Close dropped >= trend_min_atr ATRs over trend_lookback bars ending before the pattern."""
    end = b.shift(b.c, first_offset + 1)
    start = b.shift(b.c, first_offset + 1 + cfg.trend_lookback)
    a = b.shift(b.atr, first_offset + 1)
    ok = (start - end) >= cfg.trend_min_atr * a
    return ok if cfg.require_trend else np.ones(len(b.c), bool)


def _sized(b, cfg):
    return b.range >= cfg.min_range_atr * b.atr


def bullish_engulfing(b, cfg):
    s = b.shift
    tol = cfg.engulf_tolerance_atr * b.atr
    return (s(b.bear, 1) & b.bull & (b.o <= s(b.c, 1) + tol) & (b.c > s(b.o, 1))
            & (b.body > s(b.body, 1)) & _sized(b, cfg) & _prior_down(b, 1, cfg))


def hammer(b, cfg):
    return (_sized(b, cfg) & (b.body <= cfg.small_body_max * b.range) & (b.body > 0)
            & (b.lower >= cfg.hammer_wick_body * b.body)
            & (b.upper <= cfg.hammer_other_wick_max * b.range) & _prior_down(b, 0, cfg))


def morning_star(b, cfg):
    s = b.shift
    first_body, first_long = s(b.body, 2), s(b.body, 2) >= cfg.long_body_atr * s(b.atr, 2)
    star_small = s(b.body, 1) <= cfg.star_body_max * first_body
    star_low = s(b.top, 1) <= s(b.c, 2) + cfg.engulf_tolerance_atr * b.atr
    recovery = b.c >= (s(b.o, 2) + s(b.c, 2)) / 2
    return (s(b.bear, 2) & first_long & star_small & star_low & b.bull & recovery
            & _prior_down(b, 2, cfg))


def piercing_line(b, cfg):
    s = b.shift
    first_long = s(b.body, 1) >= cfg.long_body_atr * s(b.atr, 1)
    level = s(b.c, 1) + cfg.piercing_min_penetration * (s(b.o, 1) - s(b.c, 1))
    return (s(b.bear, 1) & first_long & b.bull
            & (b.o <= s(b.c, 1) + cfg.engulf_tolerance_atr * b.atr)
            & (b.c >= level) & (b.c < s(b.o, 1)) & _prior_down(b, 1, cfg))


def three_white_soldiers(b, cfg):
    s = b.shift
    ok = np.ones(len(b.c), bool)
    for k in (0, 1, 2):
        ok &= s(b.bull, k) & (s(b.body, k) >= cfg.long_body_atr * s(b.atr, k)) \
            & (s(b.upper, k) <= cfg.soldier_wick_max * s(b.range, k))
    for k in (0, 1):  # each opens inside the prior body and closes higher
        ok &= (s(b.o, k) >= s(b.o, k + 1)) & (s(b.o, k) <= s(b.c, k + 1)) \
            & (s(b.c, k) > s(b.c, k + 1))
    return ok & _prior_down(b, 2, cfg)


def dragonfly_doji(b, cfg):
    return (_sized(b, cfg) & (b.body <= cfg.doji_body_max * b.range)
            & (b.lower >= cfg.doji_long_wick_min * b.range)
            & (b.upper <= cfg.doji_other_wick_max * b.range) & _prior_down(b, 0, cfg))


BULLISH = {"bullish_engulfing": (bullish_engulfing, 2), "hammer": (hammer, 1),
           "morning_star": (morning_star, 3), "piercing_line": (piercing_line, 2),
           "three_white_soldiers": (three_white_soldiers, 3),
           "dragonfly_doji": (dragonfly_doji, 1)}
TWIN = {"bullish_engulfing": "bearish_engulfing", "hammer": "shooting_star",
        "morning_star": "evening_star", "piercing_line": "dark_cloud_cover",
        "three_white_soldiers": "three_black_crows", "dragonfly_doji": "gravestone_doji"}
NAMES = list(BULLISH) + [TWIN[k] for k in BULLISH]
CANDLES_USED = {**{k: v[1] for k, v in BULLISH.items()},
                **{TWIN[k]: v[1] for k, v in BULLISH.items()}}


def detect_candlesticks(df: pd.DataFrame, cfg: CandleConfig | None = None,
                        enabled: list[str] | None = None) -> pd.DataFrame:
    """One boolean column per pattern; True on the bar that COMPLETES the pattern."""
    cfg = cfg or CandleConfig()
    names = enabled or NAMES
    unknown = set(names) - set(NAMES)
    if unknown:
        raise ValueError(f"unknown candlestick patterns {sorted(unknown)}")
    bars = _Bars(*(df[k].to_numpy(float) for k in ("open", "high", "low", "close")),
                 atr_fn(df, cfg.atr_period).to_numpy())
    mirror = bars.reflected()
    out = {}
    with np.errstate(invalid="ignore"):
        for name, (fn, _) in BULLISH.items():
            if name in names:
                out[name] = fn(bars, cfg) & np.isfinite(bars.atr)
            if TWIN[name] in names:
                out[TWIN[name]] = fn(mirror, cfg) & np.isfinite(bars.atr)
    return pd.DataFrame(out, index=df.index)[[n for n in NAMES if n in names]]


def direction_of(name: str) -> Direction:
    return Direction.LONG if name in BULLISH else Direction.SHORT


def detections(df: pd.DataFrame, flags: pd.DataFrame) -> list[dict]:
    rows = []
    for name in flags.columns:
        for i in np.flatnonzero(flags[name].to_numpy()):
            rows.append({"name": name, "direction": direction_of(name).value, "bar": int(i),
                         "candle_time": df.index[i].to_pydatetime(),
                         "candles": CANDLES_USED[name],
                         "evidence": {k: round(float(df[k].iloc[i]), 4)
                                      for k in ("open", "high", "low", "close")}})
    return sorted(rows, key=lambda r: (r["bar"], r["name"]))
