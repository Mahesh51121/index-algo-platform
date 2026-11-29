"""SYNTHETIC test data. Seeded random walks and hand-drawn shapes: NOT market data."""
from datetime import date

import numpy as np
import pandas as pd

from app.core.enums import Timeframe
from app.data.frames import make_frame


def grid(calendar, start: date, end: date, tf: str):
    return [t for s in calendar.sessions_between(start, end)
            for t in s.required_grid(Timeframe(tf))]


def random_candles(calendar, start=date(2026, 3, 2), end=date(2026, 4, 30), tf="15m",
                   seed=7, price=20000.0, vol=0.0016, with_volume=True, instrument="NIFTY"):
    times = grid(calendar, start, end, tf)
    rng = np.random.default_rng(seed)
    n = len(times)
    drift = np.repeat(rng.normal(0, vol / 3, n // 40 + 1), 40)[:n]  # short trending regimes
    close = price * np.exp(np.cumsum(drift + rng.normal(0, vol, n)))
    open_ = np.r_[price, close[:-1]] * np.exp(rng.normal(0, vol / 5, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol / 2, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol / 2, n)))
    volume = rng.integers(1000, 9000, n).astype(float) if with_volume else np.full(n, np.nan)
    return make_frame(pd.DataFrame({"timestamp": times, "open": open_, "high": high, "low": low,
                                    "close": close, "volume": volume}), instrument, tf)


def path_candles(waypoints, wick=0.3, start=date(2026, 3, 2), tf="1d", calendar=None):
    """Candles following straight lines between (bar_index, price) waypoints."""
    xs, ys = zip(*waypoints)
    n = xs[-1] + 1
    close = np.interp(np.arange(n), xs, ys)
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + wick
    low = np.minimum(open_, close) - wick
    times = pd.date_range(pd.Timestamp(start, tz="UTC"), periods=n, freq="D")
    return make_frame(pd.DataFrame({"timestamp": times, "open": open_, "high": high, "low": low,
                                    "close": close, "volume": np.full(n, 1000.0)}), "NIFTY", tf)


def candles(rows, tf="1d"):
    """Candles from (open, high, low, close) tuples."""
    times = pd.date_range("2026-03-02", periods=len(rows), freq="D", tz="UTC")
    o, h, l, c = zip(*rows)
    return make_frame(pd.DataFrame({"timestamp": times, "open": o, "high": h, "low": l,
                                    "close": c, "volume": 1000.0}), "NIFTY", tf)
