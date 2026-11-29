"""Rolling session memory on PostgreSQL. 14 sessions is a floor: nothing is ever pruned."""
from datetime import datetime

from app.core.enums import Instrument, Timeframe
from app.data.calendar import ExchangeCalendar
from app.data.ingestion import ingest
from app.data.providers.base_provider import MarketDataProvider
from app.data.session_manager import Readiness, check_readiness, session_status
from app.database.repository import Repository


class SessionMemory:
    def __init__(self, repo: Repository, calendar: ExchangeCalendar, min_sessions: int = 14):
        self.repo, self.calendar = repo, calendar
        self.min_sessions = max(min_sessions, 14)

    def readiness(self, instrument: Instrument, timeframe: Timeframe, now: datetime,
                  warmup_bars: int = 0) -> Readiness:
        df = self.repo.load_candles(instrument, Timeframe(timeframe).value, end=now)
        return check_readiness(df, Timeframe(timeframe), self.calendar, now,
                               self.min_sessions, warmup_bars)

    def recover(self, provider: MarketDataProvider, instrument: Instrument,
                timeframe: Timeframe, now: datetime) -> dict:
        """Re-request only sessions that are missing candles. What stays missing stays missing."""
        tf = Timeframe(timeframe)
        recovered, still_missing = [], []
        for spec in self.calendar.last_completed_sessions(now, self.min_sessions):
            load = lambda s=spec: self.repo.load_candles(instrument, tf.value, s.open, s.window_end)
            if session_status(load(), tf, spec).complete:
                continue
            raw = provider.get_historical(instrument, tf, spec.open, spec.window_end)
            if len(raw):
                ingest(self.repo, raw, instrument, tf, provider.name, self.calendar,
                       provider.volume_semantics(instrument), now)
            ok = session_status(load(), tf, spec).complete
            (recovered if ok else still_missing).append(spec.day.isoformat())
        return {"recovered": recovered, "still_missing": still_missing}
