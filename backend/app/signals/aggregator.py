"""Combine strategies, chart patterns, candlesticks, regime, volume and volatility."""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.core.constants import QUALITY_SCORE_DISCLAIMER
from app.core.enums import Action, Direction
from app.core.models import TradingSignal
from app.data.calendar import ExchangeCalendar, default_calendar
from app.indicators.registry import IndicatorCache
from app.patterns.candlesticks import CandleConfig, detect_candlesticks, direction_of
from app.patterns.registry import PatternEngine, ScanResult
from app.signals import conflict, quality
from app.signals.models import AggregatedSignal, AggregationConfig
from app.strategies.base import BaseStrategy, Context

BULL, BEAR, CONFLICT = DECISIONS = ("BULLISH RESEARCH SIGNAL", "BEARISH RESEARCH SIGNAL",
                                    "CONFLICT — NO NEW SIMULATED ENTRY")
NONE, FILTERED = "NO SIGNAL", "FILTERED"


def context_frame(df: pd.DataFrame, cfg: AggregationConfig) -> pd.DataFrame:
    """Regime (+1/-1/0), ATR percentile and volume ratio; all causal."""
    ind = IndicatorCache(df)
    fast, slow = ind.get("ema", period=cfg.regime_fast), ind.get("ema", period=cfg.regime_slow)
    c = df.close
    regime = np.where((c > slow) & (fast > slow), 1, np.where((c < slow) & (fast < slow), -1, 0))
    regime = pd.Series(regime, df.index).where(slow.notna(), 0)
    atr_pct = ind.get("atr") / c
    vol_pct = atr_pct.rolling(cfg.volatility_lookback, min_periods=20).rank(pct=True)
    avg = ind.get("volume_sma", period=20).shift(1)
    return pd.DataFrame({"regime": regime, "atr_percentile": vol_pct,
                         "volume_ratio": df.volume / avg}, index=df.index)


def pattern_series(scan: ScanResult, index) -> tuple[pd.Series, pd.Series, pd.Series, dict]:
    """Breakouts collapsed to one vote per bar; plus pattern invalidation stops and quality."""
    n = len(index)
    vote, stop_l, stop_s, q = np.zeros(n), np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    by_bar: dict[int, list] = {}
    for e in scan.breakouts():
        by_bar.setdefault(e.bar, []).append(e)
    for bar, events in by_bar.items():
        dirs = {e.direction for e in events}
        if len(dirs) == 2:
            vote[bar] = np.nan  # opposite breakouts on one bar: mixed
            continue
        d = dirs.pop()
        vote[bar] = 1 if d is Direction.LONG else -1
        q[bar] = max(e.quality for e in events) / 100
        stops = [e.invalidation for e in events]
        if d is Direction.LONG:
            stop_l[bar] = max(stops)
        else:
            stop_s[bar] = min(stops)
    s = lambda a: pd.Series(a, index)
    return s(vote), s(stop_l), s(stop_s), {"quality": s(q), "events": by_bar}


@dataclass
class Analysis:
    df: pd.DataFrame
    cfg: AggregationConfig
    strategies: dict[str, BaseStrategy]
    strategy_out: dict[str, pd.DataFrame]
    patterns: ScanResult
    candles: pd.DataFrame
    context: pd.DataFrame
    frame: pd.DataFrame
    ctx: Context
    pattern_events: dict = field(default_factory=dict)

    def signal_at(self, i: int) -> AggregatedSignal:
        row, df = self.frame.iloc[i], self.df
        decision = row.decision
        side = int(row.action)
        individual = [s.signal_at(self.ctx, self.strategy_out[k], i)
                      for k, s in self.strategies.items()]
        reasons, conflicts = [], []
        votes = {}
        w = self.cfg.window
        lo = max(0, i - w + 1)
        for k, out in self.strategy_out.items():
            recent = out.signal.iloc[lo:i + 1]
            hit = recent[recent != 0]
            if len(hit):
                d = int(hit.iloc[-1])
                fam = self.strategies[k].family
                votes.setdefault(fam, []).append({"source": k, "direction": d,
                                                  "bar_time": hit.index[-1].isoformat()})
        for bar in range(lo, i + 1):
            for e in self.pattern_events.get(bar, []):
                votes.setdefault("chart_pattern", []).append(
                    {"source": e.pattern_id, "name": e.pattern_name, "key": e.key,
                     "direction": 1 if e.direction is Direction.LONG else -1,
                     "quality": e.quality, "bar_time": df.index[bar].isoformat()})
            for name in self.candles.columns[self.candles.iloc[bar].to_numpy()]:
                d = 1 if direction_of(name) is Direction.LONG else -1
                votes.setdefault("candlestick", []).append(
                    {"source": name, "direction": d, "bar_time": df.index[bar].isoformat()})
        lead = side or (1 if row.bull_w >= row.bear_w else -1)
        for fam, members in sorted(votes.items()):
            dirs = {m["direction"] for m in members}
            label = ", ".join(m.get("name", m["source"]) for m in members)
            if len(dirs) == 2:
                conflicts.append(f"{fam} mixed: {label}")
            elif dirs == {lead}:
                reasons.append(f"{fam} {'bullish' if lead > 0 else 'bearish'}: {label}")
            else:
                conflicts.append(f"{fam} {'bullish' if lead < 0 else 'bearish'}: {label}")
        filters = [f for f in str(row.filters).split(";") if f]
        if decision == NONE:
            reasons = reasons or ["no confirmed evidence on this completed candle"]
        reasons.append(f"trend regime {['bearish', 'neutral', 'bullish'][int(row.regime) + 1]}")
        if np.isfinite(row.volume_ratio):
            reasons.append(f"volume {row.volume_ratio:.2f}x average")
        else:
            reasons.append("volume unavailable for this index; not used as confirmation")
        reasons += [f"filter: {f}" for f in filters]
        stop = row.stop_long if side > 0 else row.stop_short if side < 0 else np.nan
        levels = _risk_levels_impl(self, i, side, stop) if side else {}
        sig = TradingSignal(
            strategy_id="AGGREGATE", instrument=self.ctx.instrument,
            timeframe=self.ctx.timeframe,
            action={1: Action.BUY, -1: Action.SELL, 0: Action.HOLD}[side],
            direction={1: Direction.LONG, -1: Direction.SHORT, 0: Direction.NEUTRAL}[side],
            timestamp=self.ctx.close_times[i], reference_price=float(df.close.iloc[i]),
            initial_sl=levels.get("initial_sl"), entry_price=levels.get("entry"),
            targets=levels.get("targets", []),
            target_price=(levels.get("targets") or [None])[0],
            quality_score=float(row.quality) if side else None, quality_note=QUALITY_SCORE_DISCLAIMER,
            reasons=reasons, conflicts=conflicts,
            evidence={"decision": decision, "bull_weight": float(row.bull_w),
                      "bear_weight": float(row.bear_w), "mixed_weight": float(row.mixed_w),
                      "atr_percentile": _num(row.atr_percentile),
                      "volume_ratio": _num(row.volume_ratio), "regime": int(row.regime),
                      "strategy_stop": _num(row.stop_long if side >= 0 else row.stop_short),
                      "pattern_stop": _num(row.pattern_stop_long if side >= 0
                                           else row.pattern_stop_short)})
        return AggregatedSignal(decision=decision, signal=sig, individual=individual,
                                votes=votes, filters=filters)


def _risk_levels_impl(an: "Analysis", i: int, side: int, strategy_stop: float) -> dict:
    """Indicative levels from the shared risk engine (default settings), using this candle's
    close as the entry reference. The simulated fill happens on the next candle."""
    from app.risk.stop_loss import StopConfig, initial_stop
    from app.risk.targets import TargetConfig, compute_targets
    df, cfg = an.df, StopConfig()
    atr = float(an.ctx.ind.get("atr").iloc[i])
    lo = df.low.iloc[max(0, i - cfg.swing_lookback + 1):i + 1].min()
    hi = df.high.iloc[max(0, i - cfg.swing_lookback + 1):i + 1].max()
    entry = float(df.close.iloc[i])
    r = initial_stop(side, entry, cfg, atr=atr, swing_low=lo, swing_high=hi,
                     strategy_stop=strategy_stop if np.isfinite(strategy_stop) else None)
    if r.price is None:
        return {"entry": entry}
    return {"entry": entry, "initial_sl": round(r.price, 2),
            "targets": [round(t, 2) for t in compute_targets(side, entry, r.price,
                                                              TargetConfig())]}


def _num(x):
    return float(x) if x is not None and np.isfinite(x) else None


def aggregate(sources: dict[str, pd.Series], families: dict[str, str], triggers: dict[str, str],
              ctx: pd.DataFrame, cfg: AggregationConfig,
              pattern_quality: pd.Series | None = None) -> pd.DataFrame:
    """Vectorised decision per bar. `triggers` maps source -> kind (strategy/chart_pattern/...)."""
    index = ctx.index
    votes = conflict.family_votes(sources, families, cfg.window)
    t = conflict.tally(votes, cfg.family_weights)
    trig = np.zeros(len(index))
    for name, series in sources.items():
        if triggers.get(name) in cfg.trigger_sources:
            s = series.fillna(0).to_numpy()
            trig = np.where(s > 0, np.where(trig < 0, np.nan, 1), np.where(
                s < 0, np.where(trig > 0, np.nan, -1), trig))
    bull_ok = (t.n_bull >= cfg.min_confirmations) & (t.bull_w - t.bear_w >= cfg.min_margin)
    bear_ok = (t.n_bear >= cfg.min_confirmations) & (t.bear_w - t.bull_w >= cfg.min_margin)
    if cfg.require_trigger:
        bull_ok &= trig == 1
        bear_ok &= trig == -1
    lead_w = np.where(t.bull_w >= t.bear_w, t.bull_w, t.bear_w)
    opp_w = np.where(t.bull_w >= t.bear_w, t.bear_w, t.bull_w) + 0.5 * t.mixed_w
    enough = (t.n_bull >= cfg.min_confirmations) | (t.n_bear >= cfg.min_confirmations)
    is_conflict = enough & (opp_w > 0) & (opp_w >= cfg.conflict_ratio * lead_w)
    action = np.where(bull_ok & ~is_conflict, 1, np.where(bear_ok & ~is_conflict, -1, 0))

    filters = np.full(len(index), "", dtype=object)
    regime = ctx.regime.to_numpy()
    vol = ctx.atr_percentile.to_numpy()
    vratio = ctx.volume_ratio.to_numpy()

    def block(mask, label):
        nonlocal action
        mask = mask & (action != 0)
        filters[mask] = filters[mask] + label + ";"
        action = np.where(mask, 0, action)

    with np.errstate(invalid="ignore"):
        block(vol > cfg.max_atr_percentile, "volatility above configured percentile")
        block(vol < cfg.min_atr_percentile, "volatility below configured percentile")
        if cfg.regime_filter == "block":
            block(action * regime < 0, "counter-trend regime")
        if cfg.require_volume:
            block(~(vratio >= cfg.volume_multiple), "volume not confirmed")
    lead_n = np.where(action > 0, t.n_bull, np.where(action < 0, t.n_bear,
                                                     np.maximum(t.n_bull, t.n_bear)))
    opp_n = np.where(action > 0, t.n_bear, np.where(action < 0, t.n_bull,
                                                    np.minimum(t.n_bull, t.n_bear)))
    side = np.where(action != 0, action, np.where(t.bull_w >= t.bear_w, 1, -1))
    align = np.where(regime * side > 0, 1.0, np.where(regime * side < 0, 0.0, 0.5))
    if cfg.regime_filter == "penalize":
        align = np.where(regime * side < 0, 0.0, align)
    pq = pattern_quality.to_numpy() if pattern_quality is not None else np.full(len(index), np.nan)
    pq = np.where(votes.get("chart_pattern", pd.Series(0, index)).to_numpy() * side > 0,
                  pq, np.nan) if "chart_pattern" in votes else np.full(len(index), np.nan)
    vok = np.where(np.isfinite(vratio), (vratio >= cfg.volume_multiple).astype(float), np.nan)
    q = quality.score(lead_n.astype(float), opp_n.astype(float), t.n_mixed.to_numpy(float),
                      align, pq, vok)
    decision = np.where(action > 0, BULL, np.where(action < 0, BEAR, np.where(
        is_conflict, CONFLICT, np.where(filters != "", FILTERED, NONE))))
    return pd.DataFrame({"decision": decision, "action": action, "trigger": trig, "quality": q,
                         "filters": filters, **{c: t[c] for c in t.columns},
                         **{c: ctx[c] for c in ctx.columns}}, index=index)


def analyse(df: pd.DataFrame, benchmark: pd.DataFrame | None = None, *,
            strategies: list[BaseStrategy], pattern_engine: PatternEngine | None = None,
            candle_config: CandleConfig | None = None, candlesticks: list[str] | None = None,
            config: AggregationConfig | None = None,
            calendar: ExchangeCalendar | None = None,
            pattern_scan: ScanResult | None = None) -> Analysis:
    cfg = config or AggregationConfig()
    ctx = Context(df, benchmark, calendar or default_calendar())
    outs = {s.id: s.run(ctx) for s in strategies}
    sources = {k: o.signal.astype(float) for k, o in outs.items()}
    families = {s.id: s.family for s in strategies}
    triggers = {s.id: "strategy" for s in strategies}
    scan = pattern_scan if pattern_scan is not None else (
        pattern_engine.scan(df) if pattern_engine else ScanResult([], []))
    p_vote, p_stop_l, p_stop_s, extra = pattern_series(scan, df.index)
    if pattern_engine is not None or pattern_scan is not None:
        sources["PATTERNS"], families["PATTERNS"], triggers["PATTERNS"] = \
            p_vote, "chart_pattern", "chart_pattern"
    flags = detect_candlesticks(df, candle_config, candlesticks) if candlesticks != [] else \
        pd.DataFrame(index=df.index)
    if len(flags.columns):
        bull = np.zeros(len(df), bool)
        bear = np.zeros(len(df), bool)
        for name in flags.columns:
            if direction_of(name) is Direction.LONG:
                bull |= flags[name].to_numpy()
            else:
                bear |= flags[name].to_numpy()
        sign = np.where(bull & bear, np.nan, np.where(bull, 1.0, np.where(bear, -1.0, 0.0)))
        sources["CANDLES"], families["CANDLES"], triggers["CANDLES"] = \
            pd.Series(sign, df.index), "candlestick", "candlestick"
    if not sources:
        raise ValueError("no evidence sources enabled")
    context = context_frame(df, cfg)
    frame = aggregate(sources, families, triggers, context, cfg, extra["quality"])
    # Strategy invalidation stop: the tightest valid one among sources voting this bar.
    w = cfg.window
    long_stops = [o.long_stop.where(conflict.recent(o.signal, w) > 0) for o in outs.values()]
    short_stops = [o.short_stop.where(conflict.recent(o.signal, w) < 0) for o in outs.values()]
    frame["stop_long"] = pd.concat(long_stops, axis=1).max(axis=1) if long_stops else np.nan
    frame["stop_short"] = pd.concat(short_stops, axis=1).min(axis=1) if short_stops else np.nan
    frame["pattern_stop_long"] = p_stop_l.ffill(limit=w - 1)
    frame["pattern_stop_short"] = p_stop_s.ffill(limit=w - 1)
    return Analysis(df, cfg, {s.id: s for s in strategies}, outs, scan, flags, context, frame,
                    ctx, extra["events"])
