"""Canonical candle frame: UTC DatetimeIndex = bar OPEN time; float OHLCV; volume NaN if absent."""
import numpy as np
import pandas as pd

from app.core.constants import IST, OHLCV


def make_frame(rows: pd.DataFrame, instrument: str, timeframe: str) -> pd.DataFrame:
    df = rows.copy()
    if "timestamp" in df.columns:
        df = df.set_index("timestamp")
    df.index = pd.DatetimeIndex(pd.to_datetime(df.index, utc=True), name="timestamp")
    if "volume" not in df:
        df["volume"] = np.nan
    df = df[OHLCV].astype(float).sort_index()
    if df.index.has_duplicates:
        raise ValueError("duplicate candle timestamps")
    df.attrs.update(instrument=str(instrument), timeframe=str(timeframe))
    return df


def session_dates(index: pd.DatetimeIndex) -> np.ndarray:
    """IST trading date of each bar."""
    return np.asarray(index.tz_convert(IST).date)


def volume_available(volume: pd.Series) -> bool:
    return bool((volume.fillna(0) > 0).any())
