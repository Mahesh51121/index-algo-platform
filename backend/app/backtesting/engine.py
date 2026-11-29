"""Event-driven backtest: configuration, signal sources, simulation and reproducibility."""
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, model_validator

from app.backtesting.costs import CostConfig
from app.backtesting.event_loop import SignalArrays, Simulation, build_market
from app.backtesting.metrics import compute_metrics, curves
from app.core.enums import Instrument, Timeframe
from app.data.calendar import ExchangeCalendar, default_calendar
from app.patterns.base import PatternConfig
from app.patterns.candlesticks import NAMES as CANDLE_NAMES, CandleConfig, direction_of
from app.patterns.registry import PatternEngine
from app.risk.validation import RiskConfig
from app.signals.aggregator import Analysis, analyse
from app.signals.models import AggregationConfig
from app.strategies.registry import registry


class BacktestConfig(BaseModel):
    instrument: Instrument = Instrument.NIFTY
    timeframe: Timeframe = Timeframe.M15
    start: date | None = None
    end: date | None = None
    strategies: list[str] = Field(default_factory=registry.ids)
    strategy_params: dict[str, dict] = {}
    patterns: list[str] | None = None           # None = all 20
    candlesticks: list[str] | None = None       # None = all 12, [] = off
    pattern_config: dict = {}
    candle_config: dict = {}
    aggregation: AggregationConfig = AggregationConfig()
    signal_source: str = "aggregate"            # aggregate | STR-xx | patterns | candlesticks
    risk: RiskConfig = RiskConfig()
    costs: CostConfig = CostConfig()
    initial_capital: float = Field(1_000_000, gt=0)
    intraday_square_off: bool | None = None     # default: True for 5m/15m
    use_strategy_exits: bool = True
    opposite_signal: Literal["ignore", "exit", "reverse"] = "exit"
    per_source_breakdown: bool = True
    benchmark_instrument: Instrument | None = None
    intrabar_timeframe: Timeframe | None = None  # lower timeframe used to order stop/target

    @model_validator(mode="after")
    def _check(self):
        unknown = set(self.strategies) - set(registry.ids())
        if unknown:
            raise ValueError(f"unknown strategies {sorted(unknown)}")
        for sid, params in self.strategy_params.items():
            registry.create(sid, params)  # raises on invalid params
        PatternConfig(**self.pattern_config)
        CandleConfig(**self.candle_config)
        if self.candlesticks and set(self.candlesticks) - set(CANDLE_NAMES):
            raise ValueError("unknown candlestick names")
        valid = {"aggregate", "patterns", "candlesticks", *registry.ids()}
        if self.signal_source not in valid:
            raise ValueError(f"signal_source must be one of {sorted(valid)}")
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must not be after end")
        if self.benchmark_instrument == self.instrument:
            raise ValueError("benchmark must be the other instrument")
        if self.intrabar_timeframe and (Timeframe(self.intrabar_timeframe).minutes
                                        >= Timeframe(self.timeframe).minutes):
            raise ValueError("intrabar_timeframe must be shorter than timeframe")
        return self

    def canonical(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def config_hash(self) -> str:
        return hashlib.sha256(self.canonical().encode()).hexdigest()


def data_hash(df: pd.DataFrame) -> str:
    arr = np.column_stack([df.index.asi8, df[["open", "high", "low", "close"]].to_numpy()])
    vol = df.volume.fillna(-1).to_numpy()
    return hashlib.sha256(np.ascontiguousarray(arr).tobytes() + vol.tobytes()).hexdigest()


@dataclass
class SourceResult:
    label: str
    trades: list[dict]
    events: list[dict]
    equity: pd.Series
    metrics: dict
    equity_curve: list
    drawdown_curve: list
    warnings: list[str]


@dataclass
class BacktestResult:
    config: BacktestConfig
    main: SourceResult
    breakdown: dict[str, SourceResult]
    analysis: Analysis
    config_hash: str
    data_hash: str
    warnings: list[str]

    @property
    def result_hash(self) -> str:
        def norm(t):
            return {k: (round(v, 6) if isinstance(v, float) else str(v) if not isinstance(
                v, (int, str, list, dict, type(None))) else v) for k, v in t.items()
                if k not in ("legs", "sl_history")}
        body = {"main": [norm(t) for t in self.main.trades], "metrics": self.main.metrics,
                "breakdown": {k: v.metrics for k, v in sorted(self.breakdown.items())}}
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _arrays(label: str, an: Analysis) -> SignalArrays:
    n = len(an.df)
    if label == "aggregate":
        f = an.frame
        act = f.action.to_numpy()
        return SignalArrays(label, act, act < 0, act > 0, f.stop_long.to_numpy(),
                            f.stop_short.to_numpy(), f.quality.to_numpy())
    if label == "patterns":
        vote = np.zeros(n)
        stop_l, stop_s = np.full(n, np.nan), np.full(n, np.nan)
        for bar, events in an.pattern_events.items():
            dirs = {e.direction.value for e in events}
            if len(dirs) == 1:
                vote[bar] = 1 if dirs == {"LONG"} else -1
                (stop_l if vote[bar] > 0 else stop_s)[bar] = (
                    max if vote[bar] > 0 else min)(e.invalidation for e in events)
        none = np.zeros(n, bool)
        return SignalArrays(label, vote, none, none, stop_l, stop_s)
    if label == "candlesticks":
        bull = np.zeros(n, bool)
        bear = np.zeros(n, bool)
        for name in an.candles.columns:
            hit = an.candles[name].to_numpy()
            if direction_of(name).value == "LONG":
                bull |= hit
            else:
                bear |= hit
        vote = np.where(bull & ~bear, 1.0, np.where(bear & ~bull, -1.0, 0.0))
        none = np.zeros(n, bool)
        nan = np.full(n, np.nan)
        return SignalArrays(label, vote, none, none, nan, nan)
    out = an.strategy_out[label]
    return SignalArrays(label, out.signal.to_numpy(), out.exit_long.to_numpy(),
                        out.exit_short.to_numpy(), out.long_stop.to_numpy(),
                        out.short_stop.to_numpy())


class BacktestEngine:
    def __init__(self, config: BacktestConfig, calendar: ExchangeCalendar | None = None):
        self.cfg, self.calendar = config, calendar or default_calendar()

    def analyse(self, df: pd.DataFrame, benchmark: pd.DataFrame | None) -> Analysis:
        cfg = self.cfg
        strategies = [registry.create(s, cfg.strategy_params.get(s)) for s in cfg.strategies]
        engine = PatternEngine(PatternConfig(**cfg.pattern_config), cfg.patterns)
        return analyse(df, benchmark, strategies=strategies, pattern_engine=engine,
                       candle_config=CandleConfig(**cfg.candle_config),
                       candlesticks=cfg.candlesticks, config=cfg.aggregation,
                       calendar=self.calendar)

    def run(self, df: pd.DataFrame, benchmark: pd.DataFrame | None = None,
            lower_timeframe: pd.DataFrame | None = None, progress=None,
            trade_from: pd.Timestamp | None = None) -> BacktestResult:
        """trade_from: bars before it only warm up indicators. No entries are taken there and
        equity, curves and metrics start at it, as a paper replay starting then would."""
        cfg = self.cfg
        if df.empty:
            raise ValueError("no candles in the selected range")
        self._trade_from = trade_from
        warnings = []
        if df.volume.isna().all() or (df.volume.fillna(0) == 0).all():
            warnings.append("no volume data: volume-based strategies are inactive and volume "
                            "confirmation is unavailable")
        df = self._continuous_only(df, warnings)
        if benchmark is not None:
            benchmark = benchmark[benchmark.index.isin(df.index) | (benchmark.index > df.index[-1])]
        an = self.analyse(df, benchmark)
        if progress:
            progress(0.3)
        sub = _sub_bars(df, lower_timeframe) if lower_timeframe is not None else None
        if lower_timeframe is None:
            warnings.append("no lower-timeframe data: when a bar touches both stop and target "
                            "the stop is assumed first")
        main = self._simulate(an, cfg.signal_source, sub)
        breakdown = {}
        if cfg.per_source_breakdown:
            labels = list(cfg.strategies) + ["patterns"] + (
                ["candlesticks"] if cfg.candlesticks != [] else [])
            for k, label in enumerate(labels):
                breakdown[label] = self._simulate(an, label, sub, events=False)
                if progress:
                    progress(0.3 + 0.7 * (k + 1) / len(labels))
        return BacktestResult(cfg, main, breakdown, an, cfg.config_hash(), data_hash(df),
                              warnings + main.warnings)

    def _continuous_only(self, df: pd.DataFrame, warnings: list) -> pd.DataFrame:
        """Closing-auction window prints are not tradable bars: drop them from simulation."""
        from app.data.frames import session_dates
        if Timeframe(self.cfg.timeframe) is Timeframe.D1:
            return df
        days = session_dates(df.index)
        specs = {d: self.calendar.session_for_data(d) for d in set(days)}
        keep = np.array([t < specs[d].continuous_end for t, d in
                         zip(df.index.to_pydatetime(), days)])
        if not keep.all():
            warnings.append(f"{int((~keep).sum())} closing-auction window bars excluded from "
                            "simulation")
            out = df[keep]
            out.attrs = dict(df.attrs)
            return out
        return df

    def _simulate(self, an: Analysis, label: str, sub, events: bool = True) -> SourceResult:
        cfg = self.cfg
        intraday = cfg.intraday_square_off if cfg.intraday_square_off is not None \
            else Timeframe(cfg.timeframe).is_intraday
        market = build_market(an.df, self.calendar, cfg.risk, Timeframe(cfg.timeframe))
        arrays = _arrays(label, an)
        first = 0
        trade_from = getattr(self, "_trade_from", None)
        if trade_from is not None:
            first = int(an.df.index.searchsorted(trade_from))
            action = np.array(arrays.action, dtype=float, copy=True)
            action[:first] = 0.0
            arrays = replace(arrays, action=action)
        sim = Simulation(market, arrays, cfg.risk, cfg.costs, cfg.initial_capital,
                         intraday, cfg.use_strategy_exits, cfg.opposite_signal, sub)
        sim.run()
        equity = pd.Series(sim.equity, index=an.df.index).iloc[first:]
        if equity.empty:
            equity = pd.Series([cfg.initial_capital], index=an.df.index[-1:])
        eq_curve, dd_curve = curves(equity)
        return SourceResult(label, sim.trades, sim.events if events else [], equity,
                            compute_metrics(sim.trades, equity, cfg.initial_capital),
                            eq_curve, dd_curve, sim.warnings)


def _sub_bars(df: pd.DataFrame, lower: pd.DataFrame) -> dict:
    """Map each bar index to the lower-timeframe bars inside it."""
    out = {}
    starts = df.index
    pos = np.searchsorted(lower.index.asi8, starts.asi8)
    ends = np.r_[pos[1:], len(lower)]
    for i, (a, b) in enumerate(zip(pos, ends)):
        if b > a:
            out[i] = lower.iloc[a:b]
    return out
