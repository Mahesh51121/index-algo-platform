"""Pattern detector contract, configuration and market view."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from functools import cached_property

import numpy as np
import pandas as pd

from app.core.enums import Direction
from app.indicators.volatility import atr as atr_fn
from app.indicators.volume import volume_sma
from app.patterns.pivots import Pivot


@dataclass(frozen=True)
class PatternConfig:
    """All distances are in ATR units unless the name says otherwise."""
    pivot_left: int = 3
    pivot_right: int = 3
    atr_period: int = 14
    price_tolerance_atr: float = 0.75     # two levels are "similar" within this ...
    price_tolerance_pct: float = 0.015    # ... AND within this fraction of price
    min_separation: int = 5               # bars between comparable extremes
    max_duration: int = 120
    min_height_atr: float = 2.0
    breakout_buffer_atr: float = 0.1
    invalidation_buffer_atr: float = 0.25
    expiry_bars: int = 30
    trend_lookback: int = 30
    trend_min_atr: float = 2.0
    shoulder_tolerance_atr: float = 1.25
    head_min_atr: float = 0.75
    neckline_max_slope_atr: float = 0.2   # per bar
    flat_slope_atr: float = 0.04          # per bar
    converge_ratio: float = 0.75          # end width / start width
    line_fit_tolerance_atr: float = 0.6
    pole_max_bars: int = 12
    pole_min_atr: float = 4.0
    pole_min_efficiency: float = 0.6
    flag_min_bars: int = 5
    flag_max_bars: int = 25
    flag_max_retrace: float = 0.5
    parallel_slope_atr: float = 0.08
    cup_min_bars: int = 20
    cup_max_bars: int = 120
    cup_min_depth_atr: float = 3.0
    cup_rim_tolerance_atr: float = 1.5
    cup_min_r2: float = 0.75
    min_bottom_fraction: float = 0.40     # share of closes in the lowest third: U ~0.58, V ~0.33
    handle_min_bars: int = 3
    handle_max_bars: int = 25
    handle_max_retrace: float = 0.5
    rounding_min_bars: int = 25
    rounding_max_bars: int = 100
    rounding_min_r2: float = 0.8
    rounding_recovery: float = 0.75
    volume_confirm_multiple: float = 1.2
    weight_symmetry: float = 0.3
    weight_fit: float = 0.2
    weight_trend: float = 0.2
    weight_volume: float = 0.15
    weight_breakout: float = 0.15

    def __post_init__(self):
        for name, value in self.__dict__.items():
            if value < 0 or (name.startswith(("pivot_", "atr_period")) and value < 1):
                raise ValueError(f"invalid pattern config {name}={value}")
        if not 0 < self.converge_ratio < 1 or self.flag_min_bars >= self.flag_max_bars:
            raise ValueError("invalid pattern config ranges")


@dataclass(frozen=True)
class Line:
    x1: int
    y1: float
    slope: float = 0.0

    def at(self, x: int) -> float:
        return self.y1 + self.slope * (x - self.x1)

    def negate(self) -> "Line":
        return Line(self.x1, -self.y1, -self.slope)


def flat(x: int, y: float) -> Line:
    return Line(x, y)


@dataclass(frozen=True)
class Geometry:
    """Everything a detector knows about one structure, using only bars <= t."""
    start: int
    anchors: tuple[int, ...]              # defining bar indices (used for de-duplication)
    direction: Direction
    boundary_high: float
    boundary_low: float
    up_trigger: Line | None = None        # completed close above = bullish breakout
    down_trigger: Line | None = None
    invalid_above: Line | None = None     # completed close above = invalidated
    invalid_below: Line | None = None
    neckline: Line | None = None
    stage: str = "COMPLETED"              # or FORMING
    apex: int | None = None
    expires_at: int | None = None         # structural deadline (bar index)
    components: dict = field(default_factory=dict)  # quality components in 0..1
    evidence: dict = field(default_factory=dict)
    lines: tuple = ()                     # (name, x_from, x_to, Line) chart overlays

    def mirrored(self) -> "Geometry":
        neg = lambda ln: ln.negate() if ln else None
        swap = {"upper": "lower", "lower": "upper"}
        flip = {Direction.LONG: Direction.SHORT, Direction.SHORT: Direction.LONG,
                Direction.NEUTRAL: Direction.NEUTRAL}
        return replace(
            self, direction=flip[self.direction], boundary_high=-self.boundary_low,
            boundary_low=-self.boundary_high, up_trigger=neg(self.down_trigger),
            down_trigger=neg(self.up_trigger), invalid_above=neg(self.invalid_below),
            invalid_below=neg(self.invalid_above), neckline=neg(self.neckline),
            lines=tuple((swap.get(n, n), a, b, ln.negate()) for n, a, b, ln in self.lines),
            evidence={**self.evidence, "mirrored_geometry": True})


class Market:
    def __init__(self, o, h, l, c, v, atr, vol_avg):
        self.o, self.h, self.l, self.c, self.v = o, h, l, c, v
        self.atr, self.vol_avg = atr, vol_avg

    @classmethod
    def from_frame(cls, df: pd.DataFrame, cfg: PatternConfig) -> "Market":
        return cls(*(df[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume")),
                   atr_fn(df, cfg.atr_period).to_numpy(), volume_sma(df, 20).to_numpy())

    @cached_property
    def mirror(self) -> "Market":
        return Market(-self.o, -self.l, -self.h, -self.c, self.v, self.atr, self.vol_avg)

    def came_from_above(self, start: int, level: float, cfg: PatternConfig) -> bool:
        """Prior down-move: price traded at or above `level` shortly before `start`."""
        lo = max(0, start - cfg.trend_lookback)
        return start - lo >= 3 and bool(self.h[lo:start].max() >= level)

    def prior_trend(self, start: int, cfg: PatternConfig) -> str:
        lo = max(0, start - cfg.trend_lookback)
        if start - lo < 5 or not np.isfinite(self.atr[start]):
            return "unknown"
        move = self.c[start] - self.c[lo]
        limit = cfg.trend_min_atr * self.atr[start]
        return "up" if move >= limit else "down" if move <= -limit else "flat"


def mirror_pivot(p: Pivot) -> Pivot:
    return Pivot(p.index, -p.price, "L" if p.kind == "H" else "H", p.confirmed_index)


@dataclass
class View:
    """What detectors may see at bar t."""
    t: int
    pivots: list[Pivot]  # confirmed alternating sequence (+ provisional when forming=True)
    forming: bool = False

    def mirrored(self) -> "View":
        return View(self.t, [mirror_pivot(p) for p in self.pivots], self.forming)


class PatternDetector(ABC):
    id: str
    name: str
    group: str = "other"
    rank: int = 1                 # higher rank supersedes lower on shared pivots
    every_bar: bool = False       # evaluate on every bar rather than on pivot changes
    supports_forming: bool = False
    refit: bool = False           # may update boundaries when a new pivot confirms

    @abstractmethod
    def match(self, m: Market, view: View, cfg: PatternConfig) -> Geometry | None: ...

    def tail(self, view: View, kinds: str):
        """The last len(kinds) pivots if their types match, else None."""
        got = view.pivots[-len(kinds):]
        return got if len(got) == len(kinds) and all(
            p.kind == k for p, k in zip(got, kinds)) else None


class Mirrored(PatternDetector):
    """Bearish twin: runs the bullish geometry on a price-negated market."""

    def __init__(self, inner: PatternDetector, pattern_id: str, name: str):
        self.inner, self.id, self.name = inner, pattern_id, name
        for attr in ("group", "rank", "every_bar", "supports_forming", "refit"):
            setattr(self, attr, getattr(inner, attr))

    def match(self, m, view, cfg):
        g = self.inner.match(m.mirror, view.mirrored(), cfg)
        return g.mirrored() if g else None
