"""Mandatory tests 1 and 9: output for bar i must not change when later bars are added."""
from datetime import date

import pandas as pd
import pytest

from app.indicators.registry import REQUIRED, IndicatorCache
from app.patterns.pivots import ZigZag, swing_pivots
from app.strategies.base import Context
from app.strategies.registry import registry
from tests.synthetic import random_candles

CUTS = (260, 401, 777)


@pytest.fixture(scope="module")
def data(calendar):
    a = random_candles(calendar, date(2026, 3, 2), date(2026, 5, 29))
    b = random_candles(calendar, date(2026, 3, 2), date(2026, 5, 29), seed=3, price=48000,
                       instrument="BANKNIFTY")
    return a, b


def prefix_equal(full, part):
    full = full.iloc[: len(part)]
    if isinstance(full, pd.Series):
        full, part = full.to_frame(), part.to_frame()
    pd.testing.assert_frame_equal(full, part, check_exact=False, rtol=1e-12, atol=1e-9,
                                  check_dtype=False)


@pytest.mark.parametrize("name", sorted(REQUIRED))
def test_indicators_are_causal(name, data):
    full = IndicatorCache(data[0]).get(name)
    for k in CUTS:
        prefix_equal(full, IndicatorCache(data[0].iloc[:k]).get(name))


@pytest.mark.parametrize("sid", [f"STR-{i:02d}" for i in range(1, 17)])
def test_strategies_are_causal_even_if_the_future_is_garbage(sid, data):
    df, bench = data
    strategy = registry.create(sid)
    full = strategy.run(Context(df, bench))
    for k in CUTS:
        prefix_equal(full, strategy.run(Context(df.iloc[:k], bench.iloc[:k])))
    poisoned = df.copy()
    poisoned.iloc[600:, :4] *= 3.0
    prefix_equal(full.iloc[:600], strategy.run(Context(poisoned, bench)).iloc[:600])


def test_pivots_do_not_exist_before_confirmation(data):
    df = data[0]
    everything = swing_pivots(df, 3, 3)
    assert all(p.confirmed_index == p.index + 3 for p in everything)
    for k in CUTS:
        assert swing_pivots(df.iloc[:k], 3, 3) == [p for p in everything if p.confirmed_index < k]


def test_zigzag_alternates(data):
    zz, by_bar = ZigZag(), {}
    for p in swing_pivots(data[0]):
        by_bar.setdefault(p.confirmed_index, []).append(p)
    for t in sorted(by_bar):
        zz.add(by_bar[t])
        kinds = [p.kind for p in zz.pivots]
        assert all(a != b for a, b in zip(kinds, kinds[1:]))
        assert all(p.confirmed_index <= t for p in zz.pivots)
