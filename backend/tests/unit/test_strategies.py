"""Each strategy's signals are re-checked against its documented entry rule."""
from datetime import date

import numpy as np
import pandas as pd
import pytest
import talib

from app.core.enums import Action
from app.data.frames import session_dates
from app.indicators.volume import vwap
from app.indicators.trend import supertrend, pivot_points
from app.patterns.pivots import swing_pivots
from app.strategies.base import Context
from app.strategies.registry import registry


@pytest.fixture(scope="module")
def data(calendar):
    from tests.synthetic import random_candles
    a = random_candles(calendar, date(2026, 3, 2), date(2026, 7, 31))
    b = random_candles(calendar, date(2026, 3, 2), date(2026, 7, 31), seed=9, price=48000,
                       instrument="BANKNIFTY")
    return a, b


def arrays(df):
    return [df[k].to_numpy() for k in ("high", "low", "close")]


def ind(df):
    h, l, c = arrays(df)
    s = lambda x: pd.Series(x, df.index)
    macd, sig, hist = talib.MACD(c, 12, 26, 9)
    upper, mid, lower = talib.BBANDS(c, 20, 2, 2)
    return {"c": df.close, "h": df.high, "l": df.low, "ema": lambda n: s(talib.EMA(c, n)),
            "rsi": s(talib.RSI(c, 14)), "bbu": s(upper), "bbl": s(lower),
            "macd": s(macd), "sig": s(sig), "adx": s(talib.ADX(h, l, c, 14)),
            "kcu": s(talib.EMA(c, 20) + 2 * talib.ATR(h, l, c, 10)),
            "kcl": s(talib.EMA(c, 20) - 2 * talib.ATR(h, l, c, 10))}


def crossed(a, b, up):
    b = b if isinstance(b, pd.Series) else pd.Series(b, a.index)
    return ((a > b) & (a.shift() <= b.shift())) if up else ((a < b) & (a.shift() >= b.shift()))


def rule(sid, df, bench, up):
    """Independent restatement of each entry rule: a boolean series that must hold."""
    x = ind(df)
    c, h, l = x["c"], x["h"], x["l"]
    if sid == "STR-01":
        e50 = x["ema"](50)
        return crossed(x["ema"](9), x["ema"](21), up) & ((c > e50) if up else (c < e50))
    if sid == "STR-02":
        d = supertrend(df).direction
        return (d == (1 if up else -1)) & (d.shift() == (-1 if up else 1))
    if sid == "STR-03":
        return crossed(x["rsi"], 30.0 if up else 70.0, up) & ((c > c.shift()) if up
                                                              else (c < c.shift()))
    if sid == "STR-04":
        return crossed(c, x["bbu" if up else "bbl"], up)
    if sid == "STR-05":
        return (c > h.shift().rolling(20).max()) if up else (c < l.shift().rolling(20).min())
    if sid == "STR-06":
        v = vwap(df).vwap
        return ((c > v) & (c.shift() < v.shift())) if up else ((c < v) & (c.shift() > v.shift()))
    if sid == "STR-07":
        day = session_dates(df.index)
        ref = (h if up else l).groupby(day).transform("first")  # 15m: range = first bar
        return (c > ref) if up else (c < ref)
    if sid == "STR-08":
        e50 = x["ema"](50)
        late = pd.Series(np.arange(len(df)) > 150, df.index)  # TA-Lib MACD seed differs early
        return ~late | (crossed(x["macd"], x["sig"], up) & ((c > e50) if up else (c < e50)))
    if sid == "STR-09":
        e = x["ema"](21)
        warm = pd.Series(np.arange(len(df)) > 250, df.index)
        return (~warm | (x["adx"] > 24.9)) & (((c > h.shift()) & (c > e)) if up
                                              else ((c < l.shift()) & (c < e)))
    if sid == "STR-10":
        ok = pd.Series(False, df.index)
        pivots = [p for p in swing_pivots(df) if p.kind == ("L" if up else "H")]
        for a, b in zip(pivots, pivots[1:]):
            lower_low = b.price < a.price if up else b.price > a.price
            r = x["rsi"]
            diverges = r.iloc[b.index] > r.iloc[a.index] if up else r.iloc[b.index] < r.iloc[a.index]
            if lower_low and diverges:
                ok.iloc[b.confirmed_index] = True
        return ok
    if sid == "STR-11":
        pp = pivot_points(df)
        return (c > pp.r1) if up else (c < pp.s1)
    if sid == "STR-12":
        surge = df.volume >= 1.5 * df.volume.shift().rolling(20).mean()
        return surge & ((c > h.shift().rolling(20).max()) if up
                        else (c < l.shift().rolling(20).min()))
    if sid == "STR-13":
        mid = lambda n: (h.rolling(n).max() + l.rolling(n).min()) / 2
        t, k = mid(9), mid(26)
        a, b = ((t + k) / 2).shift(26), mid(52).shift(26)
        outside = ((c > a) & (c > b) & (c > c.shift(26))) if up else \
            ((c < a) & (c < b) & (c < c.shift(26)))
        return crossed(t, k, up) & outside
    if sid == "STR-14":
        return crossed(c, x["kcu" if up else "kcl"], up)
    if sid == "STR-15":
        z = (c - c.rolling(20).mean()) / c.rolling(20).std(ddof=0)
        warm = pd.Series(np.arange(len(df)) > 250, df.index)
        return crossed(z, -2.0 if up else 2.0, up) & (~warm | (x["adx"] < 25.1))
    if sid == "STR-16":
        ratio = c / bench.close
        mom = ratio / ratio.shift(20) - 1
        e = x["ema"](50)
        return crossed(mom, 0.005 if up else -0.005, up) & ((c > e) if up else (c < e))
    raise AssertionError(sid)


def test_registry_has_sixteen_unique_strategies():
    assert registry.ids() == [f"STR-{i:02d}" for i in range(1, 17)]
    with pytest.raises(ValueError):
        registry.register(type(registry.create("STR-01")))


@pytest.mark.parametrize("sid", [f"STR-{i:02d}" for i in range(1, 17)])
def test_every_signal_satisfies_its_rule(sid, data):
    df, bench = data
    strategy = registry.create(sid)
    out = strategy.run(Context(df, bench))
    assert (out.signal != 0).any(), "fixture must exercise the strategy"
    assert (out.signal.iloc[: strategy.warmup_bars() - 1] == 0).all()
    for side in (1, -1):
        hits = out.signal == side
        assert rule(sid, df, bench, side > 0)[hits].all(), f"{sid} side {side}"
        stops = out["long_stop" if side > 0 else "short_stop"][hits]
        assert stops.notna().all()


@pytest.mark.parametrize("sid", [f"STR-{i:02d}" for i in range(1, 17)])
def test_standard_signal_hold_and_insufficient_history(sid, data):
    df, bench = data
    strategy = registry.create(sid)
    short = df.iloc[: max(strategy.warmup_bars() - 1, 1)]
    hold = strategy.evaluate(short, bench)
    assert hold.action is Action.HOLD and "insufficient history" in hold.reasons[0]
    sig = strategy.evaluate(df, bench)
    assert sig.strategy_id == sid and sig.reasons and sig.timestamp > df.index[-1]
    assert "not a probability" in sig.quality_note
    info = strategy.describe()
    assert all(info[k] for k in ("entry_rules", "exit_rules", "stop_logic", "description"))
    other = df.copy()
    other.attrs = {**df.attrs, "instrument": "BANKNIFTY"}
    assert strategy.run(Context(other, df)).attrs["unavailable"] is None


@pytest.mark.parametrize("sid", ["STR-06", "STR-12"])
def test_volume_strategies_hold_without_volume(sid, data):
    df = data[0].copy()
    df["volume"] = np.nan
    sig = registry.create(sid).evaluate(df)
    assert sig.action is Action.HOLD and "no volume data" in sig.reasons[0]


def test_unavailable_context_reasons(data, calendar):
    df, bench = data
    assert "benchmark" in registry.create("STR-16").evaluate(df).reasons[0]
    daily = df.copy()
    daily.attrs = {**df.attrs, "timeframe": "1d"}
    assert "not applicable" in registry.create("STR-07").evaluate(daily).reasons[0]


def test_orb_once_per_direction_per_session_and_needs_opening_bars(data):
    df = data[0]
    strategy = registry.create("STR-07")
    out = strategy.run(Context(df))
    for side in (1, -1):
        per_day = (out.signal == side).groupby(session_dates(df.index)).sum()
        assert per_day.max() == 1
    day = session_dates(df.index)
    target = day[out.signal.to_numpy() != 0][0]
    holed = df.drop(df.index[np.flatnonzero(day == target)[0]])
    again = strategy.run(Context(holed))
    assert (again.signal[session_dates(holed.index) == target] == 0).all()


@pytest.mark.parametrize("sid,params", [("STR-01", {"fast": 30}), ("STR-01", {"fast": 0}),
                                        ("STR-03", {"oversold": 80.0}), ("STR-02", {"x": 1}),
                                        ("STR-07", {"stop_reference": "z"})])
def test_invalid_parameters_rejected(sid, params):
    with pytest.raises(ValueError):
        registry.create(sid, params)
