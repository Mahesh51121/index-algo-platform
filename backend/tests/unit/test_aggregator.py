from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.patterns.registry import PatternEngine
from app.signals.aggregator import BEAR, BULL, CONFLICT, FILTERED, NONE, aggregate, analyse
from app.signals.models import AggregationConfig
from app.strategies.registry import registry

N = 10
IDX = pd.date_range("2026-03-02", periods=N, freq="D", tz="UTC")


def series(**hits):
    s = pd.Series(0.0, IDX)
    for bar, d in hits.items():
        s.iloc[int(bar[1:])] = d
    return s


def ctx(regime=0, vol=0.5, vratio=np.nan):
    return pd.DataFrame({"regime": regime, "atr_percentile": vol, "volume_ratio": vratio},
                        index=IDX)


def run(sources, families, triggers=None, context=None, **cfg):
    triggers = triggers or {k: "strategy" if f not in ("chart_pattern", "candlestick") else f
                            for k, f in families.items()}
    return aggregate(sources, families, triggers, context if context is not None else ctx(),
                     AggregationConfig(**cfg))


def test_spec_example_is_bullish():
    """EMA bullish, RSI bullish, W pattern confirmed, bullish engulfing, MACD neutral."""
    out = run({"STR-01": series(b5=1), "STR-03": series(b4=1), "STR-08": series(),
               "PATTERNS": series(b5=1), "CANDLES": series(b5=1)},
              {"STR-01": "trend", "STR-03": "mean_reversion", "STR-08": "trend",
               "PATTERNS": "chart_pattern", "CANDLES": "candlestick"})
    assert out.decision.iloc[5] == BULL and out.action.iloc[5] == 1
    assert out.n_bull.iloc[5] == 4 and out.decision.iloc[4] == NONE


def test_conflict_blocks_entry():
    out = run({"STR-01": series(b5=1), "STR-03": series(b5=1), "STR-15": series(b5=-1),
               "PATTERNS": series(b5=-1)},
              {"STR-01": "trend", "STR-03": "mean_reversion", "STR-15": "relative_strength",
               "PATTERNS": "chart_pattern"})
    assert out.decision.iloc[5] == CONFLICT and out.action.iloc[5] == 0


def test_correlated_strategies_count_once():
    fams = {"STR-01": "trend", "STR-02": "trend", "STR-08": "trend"}
    out = run({k: series(b5=1) for k in fams}, fams)
    assert out.n_bull.iloc[5] == 1 and out.decision.iloc[5] == NONE
    mixed = run({"STR-01": series(b5=1), "STR-02": series(b5=-1), "STR-04": series(b5=1)},
                {"STR-01": "trend", "STR-02": "trend", "STR-04": "breakout"})
    assert mixed.n_mixed.iloc[5] == 1 and mixed.decision.iloc[5] != BULL


def test_needs_a_fresh_trigger_so_signals_do_not_repeat():
    out = run({"STR-01": series(b3=1), "STR-04": series(b3=1), "CANDLES": series(b4=1)},
              {"STR-01": "trend", "STR-04": "breakout", "CANDLES": "candlestick"})
    assert list(out.decision.iloc[2:6]) == [NONE, BULL, NONE, NONE]
    assert out.n_bull.iloc[4] == 3  # window still remembers the votes, but no new trigger


def test_window_expiry():
    out = run({"STR-01": series(b1=1), "STR-04": series(b5=1)},
              {"STR-01": "trend", "STR-04": "breakout"}, window=3)
    assert out.decision.iloc[5] == NONE
    out = run({"STR-01": series(b1=1), "STR-04": series(b5=1)},
              {"STR-01": "trend", "STR-04": "breakout"}, window=5)
    assert out.decision.iloc[5] == BULL


@pytest.mark.parametrize("cfg,context,expected", [
    ({"regime_filter": "block"}, ctx(regime=-1), FILTERED),
    ({"regime_filter": "penalize"}, ctx(regime=-1), BULL),
    ({}, ctx(vol=0.995), FILTERED),
    ({"require_volume": True}, ctx(vratio=0.8), FILTERED),
    ({"require_volume": True}, ctx(vratio=1.5), BULL),
])
def test_context_filters(cfg, context, expected):
    out = run({"STR-01": series(b5=1), "STR-04": series(b5=1)},
              {"STR-01": "trend", "STR-04": "breakout"}, context=context, **cfg)
    assert out.decision.iloc[5] == expected


def test_quality_reflects_regime_and_stays_in_range():
    base = {"STR-01": series(b5=1), "STR-04": series(b5=1)}
    fams = {"STR-01": "trend", "STR-04": "breakout"}
    aligned = run(base, fams, context=ctx(regime=1)).quality.iloc[5]
    opposed = run(base, fams, context=ctx(regime=-1)).quality.iloc[5]
    assert 0 <= opposed < aligned <= 100


def test_config_validation():
    with pytest.raises(ValueError):
        AggregationConfig(regime_fast=200, regime_slow=50)
    with pytest.raises(ValueError):
        AggregationConfig(min_atr_percentile=0.9, max_atr_percentile=0.5)


@pytest.fixture(scope="module")
def market(calendar):
    from tests.synthetic import random_candles
    a = random_candles(calendar, date(2026, 3, 2), date(2026, 8, 28), seed=21)
    b = random_candles(calendar, date(2026, 3, 2), date(2026, 8, 28), seed=22, price=48000,
                       instrument="BANKNIFTY")
    return a, b


def test_full_pipeline_explains_and_preserves_individual_signals(market):
    a, b = market
    strategies = [registry.create(s) for s in registry.ids()]
    an = analyse(a, b, strategies=strategies, pattern_engine=PatternEngine())
    decisions = an.frame.decision.value_counts()
    assert decisions.get(BULL, 0) and decisions.get(BEAR, 0) and decisions.get(CONFLICT, 0)
    i = int(np.flatnonzero(an.frame.decision.to_numpy() == BULL)[0])
    sig = an.signal_at(i)
    assert sig.signal.action == "BUY" and sig.signal.reasons and sig.signal.quality_score
    assert "not a probability" in sig.signal.quality_note
    assert len(sig.individual) == 16 and any(s.action == "BUY" for s in sig.individual)
    j = int(np.flatnonzero(an.frame.decision.to_numpy() == CONFLICT)[0])
    c = an.signal_at(j)
    assert c.signal.action == "HOLD" and c.signal.conflicts
    assert any(s.action != "HOLD" for s in c.individual)  # rejected, but still visible


def test_aggregate_is_causal(market):
    a, b = market
    strategies = [registry.create(s) for s in registry.ids()]
    full = analyse(a, b, strategies=strategies, pattern_engine=PatternEngine()).frame
    k = 1900
    part = analyse(a.iloc[:k], b.iloc[:k], strategies=strategies,
                   pattern_engine=PatternEngine()).frame
    pd.testing.assert_frame_equal(full.iloc[:k], part, check_exact=False, rtol=1e-9)


def test_mixed_bar_is_carried_as_mixed_not_as_the_previous_direction():
    from app.signals.conflict import family_votes, recent
    s = pd.Series([0, 0, 1, 0, np.nan, 0, 0], dtype=float)
    out = recent(s, 3)
    assert out.iloc[3] == 1 and np.isnan(out.iloc[4:]).all()
    votes = family_votes({"CANDLES": s}, {"CANDLES": "candlestick"}, 3)
    assert votes.candlestick.isna().iloc[4:].all()
