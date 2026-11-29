"""Exchange calendar with date-effective session hours.

Each session has a continuous period (candles there are REQUIRED) and an optional window after it
(closing auction). Index prints in the window are stored when a provider sends them, are never
reported as missing, and never create entries.
"""
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

from app.core.constants import IST, UTC
from app.core.enums import Timeframe
from app.core.exceptions import CalendarCoverageError

DEFAULT_CALENDAR = Path(__file__).parent / "calendar_data" / "nse_cm.json"


@dataclass(frozen=True)
class SessionSpec:
    day: date
    open: datetime           # UTC
    continuous_end: datetime  # UTC
    window_end: datetime      # UTC
    kind: str = "regular"     # regular | special
    verified: bool = True

    def required_grid(self, tf: Timeframe) -> list[datetime]:
        tf = Timeframe(tf)
        if tf is Timeframe.D1:
            return [self.open]
        return _grid(self.open, self.open, self.continuous_end, tf.minutes)

    def optional_grid(self, tf: Timeframe) -> list[datetime]:
        tf = Timeframe(tf)
        if tf is Timeframe.D1:
            return []
        required = set(self.required_grid(tf))
        return [t for t in _grid(self.open, self.open, self.window_end, tf.minutes)
                if t not in required]

    def bar_close(self, ts: datetime, tf: Timeframe) -> datetime:
        tf = Timeframe(tf)
        if tf is Timeframe.D1:
            return self.window_end
        end = self.continuous_end if ts < self.continuous_end else self.window_end
        return min(ts + timedelta(minutes=tf.minutes), end)

    def bucket_start(self, ts: datetime, tf: Timeframe) -> datetime | None:
        tf = Timeframe(tf)
        if not self.open <= ts < self.window_end:
            return None
        if tf is Timeframe.D1:
            return self.open
        step = timedelta(minutes=tf.minutes)
        return self.open + ((ts - self.open) // step) * step


def _grid(anchor: datetime, start: datetime, end: datetime, minutes: int) -> list[datetime]:
    out, t, step = [], anchor, timedelta(minutes=minutes)
    while t < end:
        if t >= start:
            out.append(t)
        t += step
    return out


class ExchangeCalendar:
    def __init__(self, data: dict):
        self.covered_years = set(data["covered_years"])
        self.holidays = {date.fromisoformat(k): v for k, v in data["holidays"].items()}
        self.special = {date.fromisoformat(k): v for k, v in data["special_sessions"].items()}
        self.regimes = sorted(data["regimes"], key=lambda r: r["effective_from"])

    @classmethod
    def load(cls, path: Path = DEFAULT_CALENDAR) -> "ExchangeCalendar":
        return cls(json.loads(Path(path).read_text()))

    def _spec(self, day: date, raw: dict, kind: str, verified: bool) -> SessionSpec:
        def at(hhmm: str) -> datetime:
            return datetime.combine(day, time.fromisoformat(hhmm), IST).astimezone(UTC)
        return SessionSpec(day, at(raw["open"]), at(raw["continuous_end"]),
                           at(raw["window_end"]), kind, verified)

    def _regime(self, day: date) -> dict:
        return [r for r in self.regimes if date.fromisoformat(r["effective_from"]) <= day][-1]

    def is_covered(self, day: date) -> bool:
        return day.year in self.covered_years

    def session_for(self, day: date, allow_unverified: bool = False) -> SessionSpec | None:
        """Session for a date, or None for a non-trading day."""
        covered = self.is_covered(day)
        if day in self.special:
            return self._spec(day, self.special[day], "special", covered)
        if not covered and not allow_unverified:
            raise CalendarCoverageError(
                f"No verified exchange calendar for {day.year}; add its circular to nse_cm.json")
        if day.weekday() >= 5 or day in self.holidays:
            return None
        return self._spec(day, self._regime(day), "regular", covered)

    def session_for_data(self, day: date) -> SessionSpec | None:
        """For historical research: in uncovered years, a date that has data is accepted as a
        session (flagged unverified). Covered years are enforced strictly."""
        if self.is_covered(day):
            return self.session_for(day)
        if day in self.special:
            return self.session_for(day, allow_unverified=True)
        return self._spec(day, self._regime(day), "regular", False)

    def sessions_between(self, start: date, end: date) -> list[SessionSpec]:
        out, day = [], start
        while day <= end:
            spec = self.session_for(day)
            if spec:
                out.append(spec)
            day += timedelta(days=1)
        return out

    def last_completed_sessions(self, now: datetime, n: int) -> list[SessionSpec]:
        """The latest n sessions whose window has ended at or before `now` (oldest first)."""
        out: list[SessionSpec] = []
        day = now.astimezone(IST).date()
        for _ in range(n * 5 + 30):
            spec = self.session_for(day)
            if spec and spec.window_end <= now:
                out.append(spec)
                if len(out) == n:
                    return out[::-1]
            day -= timedelta(days=1)
        raise CalendarCoverageError(f"Could not find {n} completed sessions before {now}")


@lru_cache
def default_calendar() -> ExchangeCalendar:
    return ExchangeCalendar.load()
