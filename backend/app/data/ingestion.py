"""Validate -> store -> record quality events and session status, in one transaction."""
from datetime import datetime, timezone

import pandas as pd

from app.core.enums import EventType, Instrument, Timeframe
from app.core.logging import log_event
from app.data.calendar import ExchangeCalendar
from app.data.frames import session_dates
from app.data.session_manager import session_status
from app.data.validator import validate_candles
from app.database.repository import Repository


def ingest(repo: Repository, raw: pd.DataFrame, instrument: Instrument, timeframe: Timeframe,
           source: str, calendar: ExchangeCalendar, volume_semantics: str = "unknown",
           now: datetime | None = None) -> dict:
    instrument, timeframe = Instrument(instrument), Timeframe(timeframe)
    now = now or datetime.now(timezone.utc)
    repo.market_event(log_event(EventType.DATA_RECEIVED, instrument=instrument.value,
                                timeframe=timeframe.value, source=source, rows=len(raw)))
    report = validate_candles(raw, instrument.value, timeframe, calendar)
    repo.market_event(log_event(EventType.CANDLE_VALIDATED, instrument=instrument.value,
                                timeframe=timeframe.value, source=source,
                                accepted=len(report.accepted), rejected=len(report.rejected)))
    df, unfinished = report.accepted, 0
    if len(df):
        done = [calendar.session_for_data(d).bar_close(t.to_pydatetime(), timeframe) <= now
                for t, d in zip(df.index, session_dates(df.index))]
        unfinished = len(done) - sum(done)
        df = df[done]  # a still-forming candle is never stored as history
    inserted, conflicts = repo.insert_candles(instrument, timeframe.value, df, source,
                                              volume_semantics)
    for reason, count in report.reasons.items():
        repo.quality_event(instrument, timeframe.value, f"rejected:{reason}", source,
                           {"count": count, "examples": [r for r in report.rejected
                                                         if r["reason"] == reason][:5]}, now)
        repo.market_event(log_event(EventType.CANDLE_REJECTED, instrument=instrument.value,
                                    timeframe=timeframe.value, source=source, status=reason,
                                    count=count))
    for conflict in conflicts[:100]:
        repo.quality_event(instrument, timeframe.value, "conflicting_revision", source,
                           conflict, now)
    incomplete = []
    if len(df):
        days = sorted(set(session_dates(df.index)))
        stored = repo.load_candles(instrument, timeframe.value,
                                   calendar.session_for_data(days[0]).open,
                                   calendar.session_for_data(days[-1]).window_end)
        stored_days = session_dates(stored.index)
        for day in days:
            spec = calendar.session_for_data(day)
            if spec.window_end > now:
                continue  # only completed sessions enter session memory
            part = stored[stored_days == day]
            status = session_status(part, timeframe, spec)
            repo.upsert_session_status(instrument, timeframe.value, status, {
                "open": float(part["open"].iloc[0]), "high": float(part["high"].max()),
                "low": float(part["low"].min()), "close": float(part["close"].iloc[-1]),
                "source": source, "calendar_verified": spec.verified})
            if not status.complete:
                incomplete.append(day.isoformat())
                repo.quality_event(instrument, timeframe.value, "missing_candles", source,
                                   {"day": day.isoformat(), "missing": status.missing[:100]}, now)
                repo.market_event(log_event(
                    EventType.DATA_GAP_DETECTED, instrument=instrument.value,
                    timeframe=timeframe.value, source=source, day=day.isoformat(),
                    count=len(status.missing)))
        repo.market_event(log_event(
            EventType.SESSION_MEMORY_UPDATED, instrument=instrument.value,
            timeframe=timeframe.value, source=source, sessions=len(days), inserted=inserted))
    return {"received": len(raw), "accepted": len(df), "inserted": inserted,
            "unfinished_skipped": unfinished, "rejected": report.reasons,
            "conflicts": len(conflicts), "incomplete_sessions": incomplete,
            "warnings": report.warnings}
