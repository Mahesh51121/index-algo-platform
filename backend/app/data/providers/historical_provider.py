"""Serves already-stored history from PostgreSQL through the provider interface."""
from datetime import datetime

from app.data.providers.base_provider import MarketDataProvider
from app.database.repository import Repository
from app.database.session import transaction


class StoredHistoryProvider(MarketDataProvider):
    name = "database"

    def __init__(self, session_factory):
        self._factory = session_factory

    def get_historical(self, instrument, timeframe, start: datetime, end: datetime):
        with transaction(self._factory) as s:
            return Repository(s).load_candles(instrument, timeframe, start, end).reset_index()

    def volume_semantics(self, instrument):
        return "unknown"
