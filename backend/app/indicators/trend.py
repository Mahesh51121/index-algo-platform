"""Trend indicators. All causal: value at bar i uses bars <= i only."""
import numpy as np
import pandas as pd

from app.data.frames import session_dates
from app.indicators.volatility import atr


def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period, min_periods=period).mean()


def smoothed(series: pd.Series, period: int, alpha: float) -> pd.Series:
    """Recursive average seeded with the SMA of the first `period` valid values."""
    out = pd.Series(np.nan, index=series.index)
    valid = np.flatnonzero(series.notna().to_numpy())
    if len(valid) == 0 or valid[0] + period > len(series):
        return out
    seed_at = valid[0] + period - 1
    tail = series.iloc[seed_at:].copy()
    tail.iloc[0] = series.iloc[valid[0]:seed_at + 1].mean()
    out.iloc[seed_at:] = tail.ewm(alpha=alpha, adjust=False, ignore_na=True).mean().to_numpy()
    return out.where(series.notna())


def ema(series: pd.Series, period: int) -> pd.Series:
    return smoothed(series, period, 2 / (period + 1))


def wilder(series: pd.Series, period: int) -> pd.Series:
    return smoothed(series, period, 1 / period)


def adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    up, down = df.high.diff(), -df.low.diff()
    plus = up.where((up > down) & (up > 0), 0.0).where(up.notna())
    minus = down.where((down > up) & (down > 0), 0.0).where(down.notna())
    tr_s = atr(df, period)
    plus_di = 100 * wilder(plus, period) / tr_s.replace(0, np.nan)
    minus_di = 100 * wilder(minus, period) / tr_s.replace(0, np.nan)
    total = plus_di + minus_di
    dx = (100 * (plus_di - minus_di).abs() / total.replace(0, np.nan)).mask(total == 0, 0.0)
    return pd.DataFrame({"adx": wilder(dx, period), "plus_di": plus_di, "minus_di": minus_di})


def supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0) -> pd.DataFrame:
    a = atr(df, period).to_numpy()
    h, l, c = (df[k].to_numpy() for k in ("high", "low", "close"))
    n = len(df)
    line, direction = np.full(n, np.nan), np.zeros(n)
    upper = lower = np.nan
    trend = 0
    for i in range(n):
        if np.isnan(a[i]):
            continue
        mid = (h[i] + l[i]) / 2
        bu, bl = mid + multiplier * a[i], mid - multiplier * a[i]
        if trend == 0:
            upper, lower, trend = bu, bl, 1 if c[i] >= mid else -1
        else:
            upper = bu if bu < upper or c[i - 1] > upper else upper
            lower = bl if bl > lower or c[i - 1] < lower else lower
            if trend == -1 and c[i] > upper:
                trend = 1
            elif trend == 1 and c[i] < lower:
                trend = -1
        line[i] = lower if trend == 1 else upper
        direction[i] = trend
    return pd.DataFrame({"supertrend": line, "direction": direction}, index=df.index)


def ichimoku(df: pd.DataFrame, tenkan: int = 9, kijun: int = 26, senkou_b: int = 52,
             displacement: int = 26) -> pd.DataFrame:
    def mid(n):
        return (df.high.rolling(n).max() + df.low.rolling(n).min()) / 2
    t, k = mid(tenkan), mid(kijun)
    lead_a, lead_b = (t + k) / 2, mid(senkou_b)
    # span_a/span_b: cloud plotted AT this bar (computed `displacement` bars ago).
    # The backward-shifted Chikou line is deliberately not produced: it reads the future.
    return pd.DataFrame({"tenkan": t, "kijun": k, "span_a": lead_a.shift(displacement),
                         "span_b": lead_b.shift(displacement), "lead_a": lead_a,
                         "lead_b": lead_b, "chikou_reference": df.close.shift(displacement)})


def pivot_points(df: pd.DataFrame, period: str = "day") -> pd.DataFrame:
    """Classic floor pivots from the PREVIOUS day/week/month's high, low and close."""
    days = pd.DatetimeIndex(pd.to_datetime(session_dates(df.index)))
    if period == "day":
        keys = days
    elif period in ("week", "month"):
        keys = days.to_period("W" if period == "week" else "M").start_time
    else:
        raise ValueError("period must be day, week or month")
    keys = pd.Series(keys, index=df.index)
    hlc = df.groupby(keys).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    prev = hlc.shift(1)
    p = (prev.high + prev.low + prev.close) / 3
    rng = prev.high - prev.low
    table = pd.DataFrame({"pivot": p, "r1": 2 * p - prev.low, "s1": 2 * p - prev.high,
                          "r2": p + rng, "s2": p - rng,
                          "r3": prev.high + 2 * (p - prev.low),
                          "s3": prev.low - 2 * (prev.high - p)})
    out = table.reindex(keys.to_numpy())
    out.index = df.index
    return out
