"""Volume indicators.

An index has no traded volume of its own. When volume is missing or zero these return NaN
rather than a number that looks meaningful.
"""
import numpy as np
import pandas as pd

from app.data.frames import session_dates, volume_available


def vwap(df: pd.DataFrame, fallback: str = "none") -> pd.DataFrame:
    """Session-anchored VWAP; resets every IST date. fallback='twap' gives an explicitly
    labelled time-weighted average (kind=0) when there is no volume."""
    if fallback not in ("none", "twap"):
        raise ValueError("fallback must be 'none' or 'twap'")
    typical = (df.high + df.low + df.close) / 3
    day = pd.Series(session_dates(df.index), index=df.index)
    nan = pd.Series(np.nan, index=df.index)
    if str(df.attrs.get("timeframe")) == "1d":
        return pd.DataFrame({"vwap": nan, "is_volume_weighted": 0.0})
    if volume_available(df.volume):
        # A single unknown volume poisons the rest of that session.
        unknown = df.volume.isna().astype(int).groupby(day).cummax().astype(bool)
        vol = df.volume.fillna(0)
        cum = vol.groupby(day).cumsum()
        value = (typical * vol).groupby(day).cumsum() / cum.replace(0, np.nan)
        return pd.DataFrame({"vwap": value.mask(unknown), "is_volume_weighted": 1.0})
    if fallback == "twap":
        value = typical.groupby(day).cumsum() / (typical.groupby(day).cumcount() + 1)
        return pd.DataFrame({"vwap": value, "is_volume_weighted": 0.0})
    return pd.DataFrame({"vwap": nan, "is_volume_weighted": 0.0})


def volume_sma(df: pd.DataFrame, period: int = 20) -> pd.Series:
    out = df.volume.rolling(period).mean()
    return out.where(out > 0)
