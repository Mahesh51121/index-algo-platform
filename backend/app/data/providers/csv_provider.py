from datetime import datetime
from pathlib import Path

import pandas as pd

from app.core.exceptions import ProviderError
from app.data.providers.base_provider import MarketDataProvider

_ALIASES = {"datetime": "timestamp", "date": "timestamp", "time": "timestamp",
            "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"}


def read_csv(source) -> pd.DataFrame:
    """Reads a path or file-like object. Values stay as text; the validator parses them."""
    df = pd.read_csv(source, dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    if "date" in df.columns and "time" in df.columns:
        df["timestamp"] = df.pop("date") + " " + df.pop("time")
    df = df.rename(columns={k: v for k, v in _ALIASES.items() if k in df.columns})
    missing = {"timestamp", "open", "high", "low", "close"} - set(df.columns)
    if missing:
        raise ProviderError(f"CSV missing columns: {sorted(missing)}")
    return df


class CsvProvider(MarketDataProvider):
    name = "csv"

    def __init__(self, directory: Path, volume_semantic: str = "unknown"):
        self.directory, self._semantic = Path(directory), volume_semantic

    def get_historical(self, instrument, timeframe, start: datetime, end: datetime):
        path = self.directory / f"{instrument}_{timeframe}.csv"
        if not path.is_file():
            raise ProviderError(f"no file {path.name}")
        df = read_csv(path)
        ts = pd.to_datetime(df["timestamp"], format="mixed")
        ts = ts.dt.tz_localize("Asia/Kolkata") if ts.dt.tz is None else ts
        return df[(ts >= start) & (ts <= end)]

    def volume_semantics(self, instrument):
        return self._semantic
