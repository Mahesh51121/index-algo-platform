"""Session completeness, gap detection and LIVE history readiness."""
from dataclasses import asdict, dataclass, field
from datetime import date, datetime

import pandas as pd

from app.core.enums import Timeframe
from app.core.exceptions import CalendarCoverageError
from app.data.calendar import ExchangeCalendar, SessionSpec
from app.data.frames import session_dates


@dataclass
class SessionStatus:
    day: date
    kind: str
    expected: int
    actual: int
    missing: list[str]

    @property
    def complete(self) -> bool:
        return not self.missing


def session_status(df: pd.DataFrame, tf: Timeframe, spec: SessionSpec) -> SessionStatus:
    present = set(df.index[session_dates(df.index) == spec.day].to_pydatetime()) if len(df) else set()
    required = spec.required_grid(tf)
    missing = [t.isoformat() for t in required if t not in present]
    return SessionStatus(spec.day, spec.kind, len(required), len(required) - len(missing), missing)


def find_gaps(df: pd.DataFrame, tf: Timeframe, calendar: ExchangeCalendar,
              now: datetime | None = None) -> list[SessionStatus]:
    """Incomplete sessions between the first and last stored candle. In uncovered years only
    within-day gaps on dates that have data can be detected."""
    if df.empty:
        return []
    days = sorted(set(session_dates(df.index)))
    specs: dict[date, SessionSpec] = {}
    for day in days:
        spec = calendar.session_for_data(day)
        if spec:
            specs[day] = spec
    covered = [d for d in days if calendar.is_covered(d)]
    if covered:
        for spec in calendar.sessions_between(covered[0], covered[-1]):
            specs.setdefault(spec.day, spec)
    statuses = (session_status(df, tf, specs[d]) for d in sorted(specs)
                if now is None or specs[d].window_end <= now)
    return [s for s in statuses if not s.complete]


@dataclass
class Readiness:
    ready: bool
    required_sessions: int
    complete_sessions: int
    warmup_required_bars: int
    available_bars: int
    reasons: list[str] = field(default_factory=list)
    incomplete: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def check_readiness(df: pd.DataFrame, tf: Timeframe, calendar: ExchangeCalendar, now: datetime,
                    min_sessions: int = 14, warmup_bars: int = 0) -> Readiness:
    """Gate for LIVE signal generation. Fails closed."""
    min_sessions = max(min_sessions, 14)
    available = int(len(df))
    try:
        specs = calendar.last_completed_sessions(now, min_sessions)
    except CalendarCoverageError as exc:
        return Readiness(False, min_sessions, 0, warmup_bars, available, [str(exc)])
    statuses = [session_status(df, tf, s) for s in specs]
    bad = [s for s in statuses if not s.complete]
    reasons = []
    if bad:
        reasons.append(f"{len(bad)} of the last {min_sessions} completed sessions are "
                       f"missing candles")
    if available < warmup_bars:
        reasons.append(f"indicator warm-up needs {warmup_bars} bars, only {available} stored")
    return Readiness(not reasons, min_sessions, len(statuses) - len(bad), warmup_bars, available,
                     reasons, [{"day": s.day.isoformat(), "missing": len(s.missing)} for s in bad])


def check_readiness_from_data(df: pd.DataFrame, tf: Timeframe, calendar: ExchangeCalendar,
                              min_sessions: int = 14, warmup_bars: int = 0) -> Readiness:
    """Readiness for historical REPLAY: the last `min_sessions` session dates present in `df`
    (all bars before the replay point) must each be complete. Works in years whose calendar
    is unverified; LIVE uses the strict calendar-based check_readiness instead."""
    min_sessions = max(min_sessions, 14)
    days = sorted(set(session_dates(df.index)))[-min_sessions:] if len(df) else []
    statuses = [session_status(df, tf, calendar.session_for_data(d)) for d in days]
    bad = [s for s in statuses if not s.complete]
    reasons = []
    if len(days) < min_sessions:
        reasons.append(f"only {len(days)} sessions of history before this point; "
                       f"{min_sessions} required")
    if bad:
        reasons.append(f"{len(bad)} of the last {len(days)} sessions are missing candles")
    if len(df) < warmup_bars:
        reasons.append(f"indicator warm-up needs {warmup_bars} bars, only {len(df)} stored")
    return Readiness(not reasons, min_sessions, len(statuses) - len(bad), warmup_bars, len(df),
                     reasons, [{"day": s.day.isoformat(), "missing": len(s.missing)} for s in bad])
