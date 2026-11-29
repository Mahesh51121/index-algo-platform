"""Indicators against independent references: TA-Lib, Wilder's worked RSI example, hand calcs."""
from datetime import date

import numpy as np
import pandas as pd
import pytest
import talib

from app.indicators import momentum, trend, volatility, volume
from app.indicators.registry import REQUIRED, IndicatorCache, resolve, warmup_bars
from tests.synthetic import candles, random_candles


@pytest.fixture(scope="module")
def df(calendar):
    return random_candles(calendar, date(2026, 3, 9), date(2026, 5, 29))


def same(actual, expected, skip=0, tol=1e-7):
    a, e = np.asarray(actual, float)[skip:], np.asarray(expected, float)[skip:]
    np.testing.assert_allclose(a, e, rtol=tol, atol=tol, equal_nan=True)


def test_nineteen_indicators_registered(df):
    assert len(REQUIRED) == 19
    cache = IndicatorCache(df)
    for name in REQUIRED:
        out = cache.get(name)
        assert len(out) == len(df)
        assert np.isfinite(np.asarray(out.iloc[-1], float)).any(), name
        assert cache.get(name) is out  # reused, not recalculated


@pytest.mark.parametrize("n", [9, 21, 50, 200])
def test_ema_matches_talib(df, n):
    same(trend.ema(df.close, n), talib.EMA(df.close.to_numpy(), n))


@pytest.mark.parametrize("n", [20, 50, 200])
def test_sma_matches_talib(df, n):
    same(trend.sma(df.close, n), talib.SMA(df.close.to_numpy(), n))


def test_rsi_atr_match_talib(df):
    h, l, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    same(momentum.rsi(df.close), talib.RSI(c, 14))
    same(volatility.atr(df), talib.ATR(h, l, c, 14))


def test_adx_macd_match_talib_after_seed_decay(df):
    h, l, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    ours = trend.adx(df)
    same(ours.adx, talib.ADX(h, l, c, 14), skip=400, tol=1e-6)
    same(ours.plus_di, talib.PLUS_DI(h, l, c, 14), skip=400, tol=1e-6)
    same(ours.minus_di, talib.MINUS_DI(h, l, c, 14), skip=400, tol=1e-6)
    line, sig, hist = talib.MACD(c, 12, 26, 9)
    m = momentum.macd(df.close)
    same(m.macd, line, skip=400)
    same(m.signal, sig, skip=400)
    same(m.histogram, hist, skip=400)


def test_bollinger_donchian_match_talib(df):
    upper, mid, lower = talib.BBANDS(df.close.to_numpy(), 20, 2, 2)
    bb = volatility.bollinger(df.close)
    same(bb.upper, upper, tol=1e-6)
    same(bb.middle, mid)
    same(bb.lower, lower, tol=1e-6)
    d = volatility.donchian(df)
    same(d.upper, talib.MAX(df.high.to_numpy(), 20))
    same(d.lower, talib.MIN(df.low.to_numpy(), 20))


def test_wilder_rsi_worked_example():
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89,
              46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64]
    out = momentum.rsi(pd.Series(closes)).to_numpy()
    assert np.isnan(out[:14]).all()
    # Published values are rounded from rounded intermediates.
    np.testing.assert_allclose(out[14:], [70.53, 66.32, 66.55, 69.41, 66.36, 57.97], atol=0.1)


def test_keltner_and_ichimoku_against_direct_formula(df):
    k = volatility.keltner(df)
    h, l, c = (df[x].to_numpy() for x in ("high", "low", "close"))
    same(k.upper, talib.EMA(c, 20) + 2 * talib.ATR(h, l, c, 10))
    ik = trend.ichimoku(df)
    i = 300
    mid = lambda end, n: (h[end - n + 1:end + 1].max() + l[end - n + 1:end + 1].min()) / 2
    assert ik.tenkan.iloc[i] == pytest.approx(mid(i, 9))
    assert ik.span_a.iloc[i] == pytest.approx((mid(i - 26, 9) + mid(i - 26, 26)) / 2)
    assert ik.span_b.iloc[i] == pytest.approx(mid(i - 26, 52))


def test_supertrend_invariants(df):
    st = trend.supertrend(df).dropna()
    st = st[st.direction != 0]
    close = df.close.reindex(st.index)
    assert (close[st.direction == 1] >= st.supertrend[st.direction == 1]).all()
    assert (close[st.direction == -1] <= st.supertrend[st.direction == -1]).all()
    same_dir = st.direction == st.direction.shift(1)
    move = st.supertrend.diff()
    assert (move[same_dir & (st.direction == 1)] >= -1e-9).all()
    assert (move[same_dir & (st.direction == -1)] <= 1e-9).all()


def test_vwap_resets_each_session_and_refuses_missing_volume(calendar):
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 10))
    v = volume.vwap(df).vwap
    typical = (df.high + df.low + df.close) / 3
    first_second_day = df.index[25]
    assert v.loc[first_second_day] == pytest.approx(typical.loc[first_second_day])
    day1 = df.iloc[:25]
    assert v.iloc[24] == pytest.approx((typical.iloc[:25] * day1.volume).sum() / day1.volume.sum())
    none = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 10), with_volume=False)
    assert volume.vwap(none).vwap.isna().all()
    assert volume.volume_sma(none).isna().all()
    twap = volume.vwap(none, fallback="twap")
    assert twap.vwap.notna().all() and (twap.is_volume_weighted == 0).all()
    assert volume.volume_sma(df).iloc[-1] == pytest.approx(df.volume.iloc[-20:].mean())


def test_pivot_points_use_previous_session_only(calendar):
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 11))
    pp = trend.pivot_points(df)
    assert pp.iloc[:25].isna().all().all()
    prev = df.iloc[25:50]
    p = (prev.high.max() + prev.low.min() + prev.close.iloc[-1]) / 3
    np.testing.assert_allclose(pp["pivot"].iloc[50:], p)
    assert pp.r1.iloc[60] == pytest.approx(2 * p - prev.low.min())


def test_short_input_nan_and_bad_params():
    tiny = candles([(1, 2, 1, 2)] * 3, tf="1d")
    for name in ("EMA_200", "RSI_14", "ATR_14", "ADX_14", "BOLLINGER", "ICHIMOKU"):
        assert np.isnan(np.asarray(IndicatorCache(tiny).get(name).iloc[-1], float)).any()
    for bad in ({"period": 0}, {"period": 2.5}, {"nonsense": 1}):
        with pytest.raises(ValueError):
            resolve("ema", **bad)
    assert warmup_bars("EMA_200") == 600
    flat = pd.Series([5.0] * 40)
    assert momentum.rsi(flat).iloc[-1] == 50.0


def test_interior_nan_does_not_poison_later_values():
    s = pd.Series(np.arange(1.0, 41))
    s.iloc[30] = np.nan
    out = trend.ema(s, 5)
    assert np.isnan(out.iloc[30]) and np.isfinite(out.iloc[31:]).all()
