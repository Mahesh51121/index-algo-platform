import pytest

from app.patterns.candlesticks import (NAMES, TWIN, CandleConfig, detect_candlesticks,
                                       detections)
from tests.pattern_shapes import reflect
from tests.synthetic import candles

# Ten falling candles give the prior downtrend; ATR ~ 2.
DOWN = [(100 - 2 * i, 100.5 - 2 * i, 97.5 - 2 * i, 98 - 2 * i) for i in range(16)]  # close 68
CASES = {
    "bullish_engulfing": [(69, 69.4, 66.6, 67), (67, 70.5, 66.8, 70)],
    "hammer": [(69, 69.6, 64, 69.5)],
    "morning_star": [(69, 69.3, 64.8, 65), (65, 65.4, 64, 64.6), (64.8, 68.2, 64.5, 68)],
    "piercing_line": [(69, 69.3, 64.8, 65), (65, 68, 64.6, 67.5)],
    "three_white_soldiers": [(68, 70.2, 67.8, 70), (69.6, 72.2, 69.4, 72),
                             (71.6, 74.6, 71.4, 74.4)],
    "dragonfly_doji": [(68, 68.1, 64.5, 68)],
}


def run(rows, **cfg):
    df = candles(DOWN + rows)
    return df, detect_candlesticks(df, CandleConfig(**cfg))


def test_twelve_named_detectors():
    assert len(NAMES) == 12 and len(set(NAMES)) == 12


@pytest.mark.parametrize("name", sorted(CASES))
def test_bullish_pattern_fires_on_completing_bar_only(name):
    df, flags = run(CASES[name])
    assert flags[name].iloc[-1]
    assert not flags[name].iloc[:-1].any()
    assert not flags[TWIN[name]].any()


@pytest.mark.parametrize("name", sorted(CASES))
def test_bearish_twin_on_reflected_candles(name):
    df = reflect(candles(DOWN + CASES[name]), 300)
    flags = detect_candlesticks(df)
    assert flags[TWIN[name]].iloc[-1] and not flags[name].any()


@pytest.mark.parametrize("name", sorted(CASES))
def test_trend_context_is_required(name):
    flat = [(68, 68.5, 67.5, 68)] * 16
    df = candles(flat + CASES[name])
    assert not detect_candlesticks(df)[name].iloc[-1]
    assert detect_candlesticks(df, CandleConfig(require_trend=False))[name].iloc[-1] or \
        name in ("morning_star", "piercing_line")  # also need a long first body vs ATR


@pytest.mark.parametrize("name,rows", [
    ("hammer", [(68.6, 69.8, 66.8, 69.6)]),                     # lower wick 1.8x body
    ("hammer", [(66, 69.6, 64, 69.5)]),                         # body too big
    ("bullish_engulfing", [(69, 69.4, 66.6, 67), (67, 68.5, 66.8, 68)]),  # does not engulf
    ("piercing_line", [(69, 69.3, 64.8, 65), (65, 66, 64.6, 66)]),        # < 50% recovery
    ("dragonfly_doji", [(68, 69.5, 64.5, 68)]),                 # upper wick too long
    ("three_white_soldiers", [(68, 70.2, 67.8, 70), (69.6, 72.2, 69.4, 72),
                              (71.6, 72.6, 71.4, 72.4)]),       # third body too small
])
def test_near_misses(name, rows):
    assert not run(rows)[1][name].iloc[-1]


def test_thresholds_are_configurable():
    rows = [(69, 69.6, 66.5, 69.5)]  # lower wick 2.5 = 5x body
    assert run(rows)[1]["hammer"].iloc[-1]
    assert not run(rows, hammer_wick_body=6.0)[1]["hammer"].iloc[-1]
    with pytest.raises(ValueError):
        CandleConfig(doji_body_max=-1)


def test_detection_records_and_causality():
    df, flags = run(CASES["morning_star"])
    (rec,) = detections(df, flags)
    assert rec["name"] == "morning_star" and rec["candles"] == 3
    assert rec["candle_time"] == df.index[-1]
    shorter = detect_candlesticks(df.iloc[:-1])
    assert not shorter["morning_star"].any()  # needs the completed third candle
    pd_equal = (flags.iloc[:-1].to_numpy() == shorter.to_numpy()).all()
    assert pd_equal


def test_causal_on_noisy_data(calendar):
    from datetime import date
    from tests.synthetic import random_candles
    df = random_candles(calendar, date(2026, 3, 2), date(2026, 5, 29))
    full = detect_candlesticks(df, CandleConfig(require_trend=False))
    assert full.any().all(), "every detector should fire somewhere on noisy data"
    for k in (300, 777):
        part = detect_candlesticks(df.iloc[:k], CandleConfig(require_trend=False))
        assert (full.iloc[:k].to_numpy() == part.to_numpy()).all()
