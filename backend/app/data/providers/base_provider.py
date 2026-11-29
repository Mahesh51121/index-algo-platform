"""Read-only market-data interface. It intentionally has no order methods."""
from abc import ABC, abstractmethod
from datetime import datetime

import pandas as pd

from app.core.enums import Instrument, Timeframe


class MarketDataProvider(ABC):
    name: str = "base"

    @abstractmethod
    def get_historical(self, instrument: Instrument, timeframe: Timeframe,
                       start: datetime, end: datetime) -> pd.DataFrame:
        """Raw candles with columns timestamp, open, high, low, close, volume."""

    @abstractmethod
    def volume_semantics(self, instrument: Instrument) -> str:
        """none_index | exchange_traded | futures_proxy | unknown"""

    def status(self) -> dict:
        return {"provider": self.name, "available": True}
