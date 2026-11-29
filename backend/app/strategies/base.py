"""Common strategy contract.

compute() is vectorised but causal: row i may only use bars <= i (enforced by the
prefix-invariance tests). The same code runs in backtests and on the latest live window.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
import pandas as pd

from app.core.enums import Action, Direction, Timeframe
from app.core.models import TradingSignal
from app.data.calendar import ExchangeCalendar, default_calendar
from app.data.frames import session_dates, volume_available
from app.indicators.registry import IndicatorCache


@dataclass
class Context:
    df: pd.DataFrame
    benchmark: pd.DataFrame | None = None
    calendar: ExchangeCalendar = field(default_factory=default_calendar)

    def __post_init__(self):
        self.ind = IndicatorCache(self.df)
        self.timeframe = Timeframe(self.df.attrs["timeframe"])
        self.instrument = self.df.attrs["instrument"]

    @cached_property
    def days(self) -> np.ndarray:
        return session_dates(self.df.index)

    @cached_property
    def close_times(self) -> list:
        specs = {d: self.calendar.session_for_data(d) for d in set(self.days)}
        return [specs[d].bar_close(t, self.timeframe) if specs[d] else t
                for t, d in zip(self.df.index.to_pydatetime(), self.days)]


def cross_up(a: pd.Series, b) -> pd.Series:
    b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
    return (a > b) & (a.shift(1) <= b.shift(1))


def cross_down(a: pd.Series, b) -> pd.Series:
    b = b if isinstance(b, pd.Series) else pd.Series(b, index=a.index)
    return (a < b) & (a.shift(1) >= b.shift(1))


class BaseStrategy(ABC):
    id: str
    name: str
    family: str  # correlation group used by the aggregator
    description: str
    entry_rules: str
    exit_rules: str
    stop_logic: str
    default_params: dict = {}
    timeframes: tuple = tuple(Timeframe)
    instruments: tuple = ("NIFTY", "BANKNIFTY")
    requires_volume: bool = False
    requires_benchmark: bool = False

    def __init__(self, params: dict | None = None):
        params = params or {}
        unknown = set(params) - set(self.default_params)
        if unknown:
            raise ValueError(f"{self.id}: unknown parameters {sorted(unknown)}")
        for key, value in params.items():
            default = self.default_params[key]
            if isinstance(default, bool):
                ok = isinstance(value, bool)
            elif isinstance(default, int):
                ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
            elif isinstance(default, float):
                ok = isinstance(value, (int, float)) and np.isfinite(value) and value >= 0
            else:
                ok = isinstance(value, type(default))
            if not ok:
                raise ValueError(f"{self.id}.{key}: invalid value {value!r}")
        self.params = {**self.default_params, **params}
        self.validate()

    def validate(self) -> None:  # noqa: B027 - optional hook for subclasses
        """Cross-parameter checks."""

    @abstractmethod
    def warmup_bars(self) -> int: ...

    @abstractmethod
    def compute(self, ctx: Context) -> pd.DataFrame:
        """Columns: buy, sell, exit_long, exit_short (bool); long_stop, short_stop (strategy
        invalidation price); any other numeric columns become signal evidence."""

    @abstractmethod
    def explain(self, row: pd.Series, side: int) -> str: ...

    def unavailable(self, ctx: Context) -> str | None:
        if ctx.timeframe not in self.timeframes:
            return f"not applicable to the {ctx.timeframe} timeframe"
        if ctx.instrument not in self.instruments:
            return f"not applicable to {ctx.instrument}"
        if self.requires_volume and not volume_available(ctx.df.volume):
            return "no volume data: index volume is not traded volume; supply a proxy"
        if self.requires_benchmark and ctx.benchmark is None:
            return "benchmark series unavailable"
        if len(ctx.df) < self.warmup_bars():
            return f"insufficient history: need {self.warmup_bars()} bars, have {len(ctx.df)}"
        return None

    def run(self, ctx: Context) -> pd.DataFrame:
        """compute() plus a signed `signal` column; silent during warm-up or when unavailable."""
        reason = self.unavailable(ctx)
        index = ctx.df.index
        if reason:
            out = pd.DataFrame({"buy": False, "sell": False, "exit_long": False,
                                "exit_short": False, "long_stop": np.nan,
                                "short_stop": np.nan, "signal": 0}, index=index)
        else:
            out = self.compute(ctx)
            for col in ("buy", "sell", "exit_long", "exit_short"):
                out[col] = out[col].fillna(False).astype(bool)
            out.iloc[: self.warmup_bars() - 1, [out.columns.get_loc("buy"),
                                                out.columns.get_loc("sell")]] = False
            clash = out.buy & out.sell
            out["signal"] = np.where(clash, 0, out.buy.astype(int) - out.sell.astype(int))
        out.attrs["unavailable"] = reason
        return out

    def signal_at(self, ctx: Context, out: pd.DataFrame, i: int) -> TradingSignal:
        row, side = out.iloc[i], int(out["signal"].iloc[i])
        evidence = {k: round(float(v), 4) for k, v in row.items()
                    if k not in ("buy", "sell", "exit_long", "exit_short", "signal")
                    and isinstance(v, (int, float, np.floating)) and np.isfinite(v)}
        if side:
            reasons = [self.explain(row, side)]
        else:
            reasons = [out.attrs.get("unavailable") or (
                "warm-up period" if i < self.warmup_bars() - 1
                else "entry conditions not met on this completed candle")]
        stop = row["long_stop"] if side > 0 else row["short_stop"] if side < 0 else np.nan
        return TradingSignal(
            strategy_id=self.id, instrument=ctx.instrument, timeframe=ctx.timeframe,
            action={1: Action.BUY, -1: Action.SELL, 0: Action.HOLD}[side],
            direction={1: Direction.LONG, -1: Direction.SHORT, 0: Direction.NEUTRAL}[side],
            timestamp=ctx.close_times[i], reference_price=float(ctx.df.close.iloc[i]),
            initial_sl=float(stop) if np.isfinite(stop) else None,
            reasons=reasons, evidence=evidence)

    def evaluate(self, df: pd.DataFrame, benchmark: pd.DataFrame | None = None,
                 calendar: ExchangeCalendar | None = None) -> TradingSignal:
        """Signal for the last candle of `df`, which must be complete."""
        if df.empty:
            raise ValueError("no candles")
        ctx = Context(df, benchmark, calendar or default_calendar())
        return self.signal_at(ctx, self.run(ctx), len(df) - 1)

    def describe(self) -> dict:
        return {"id": self.id, "name": self.name, "family": self.family,
                "description": self.description, "entry_rules": self.entry_rules,
                "exit_rules": self.exit_rules, "stop_logic": self.stop_logic,
                "params": self.params, "timeframes": [t.value for t in self.timeframes],
                "requires_volume": self.requires_volume,
                "requires_benchmark": self.requires_benchmark,
                "warmup_bars": self.warmup_bars()}


def frame(buy, sell, exit_long, exit_short, long_stop, short_stop, **evidence) -> pd.DataFrame:
    return pd.DataFrame({"buy": buy, "sell": sell, "exit_long": exit_long,
                         "exit_short": exit_short, "long_stop": long_stop,
                         "short_stop": short_stop, **evidence})


def swing_low(df, n):
    return df.low.rolling(n).min()


def swing_high(df, n):
    return df.high.rolling(n).max()
