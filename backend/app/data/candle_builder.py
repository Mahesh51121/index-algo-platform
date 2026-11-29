"""Tick -> candle aggregation. Never synthesises candles; flags partial ones so they cannot signal."""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.constants import IST
from app.core.enums import EventType, Instrument, Timeframe
from app.core.logging import log_event
from app.core.models import Candle
from app.data.calendar import ExchangeCalendar, SessionSpec


@dataclass(frozen=True)
class Tick:
    instrument: Instrument
    price: float
    exchange_time: datetime
    cumulative_volume: float | None = None  # None for indices


@dataclass
class _Bar:
    spec: SessionSpec
    start: datetime
    close_at: datetime
    open: float
    high: float
    low: float
    close: float
    first_time: datetime
    last_time: datetime
    vol_start: float | None
    vol_end: float | None
    partial: str | None = None


class CandleBuilder:
    """One instrument and timeframe."""

    def __init__(self, instrument: Instrument, timeframe: Timeframe, calendar: ExchangeCalendar,
                 source: str = "kite_stream", max_tick_gap: timedelta = timedelta(seconds=60),
                 grace: timedelta = timedelta(seconds=2), dedupe_size: int = 20000):
        self.instrument, self.timeframe = Instrument(instrument), Timeframe(timeframe)
        self.calendar, self.source = calendar, source
        self.max_tick_gap, self.grace = max_tick_gap, grace
        self._bar: _Bar | None = None
        self._seen: OrderedDict = OrderedDict()
        self._dedupe_size = dedupe_size
        self._last_emitted: datetime | None = None
        self._connected_since: datetime | None = None
        self.stats = {"accepted": 0, "duplicate": 0, "late": 0, "invalid": 0}
        self.gaps: list[dict] = []

    def on_connect(self, at: datetime) -> None:
        self._connected_since = at

    def on_disconnect(self, at: datetime) -> None:
        self._connected_since = None
        if self._bar:
            self._bar.partial = "disconnected during bar"

    def on_tick(self, tick: Tick, received_at: datetime | None = None) -> list[Candle]:
        """Feed one tick; returns any candles completed by it."""
        t = tick.exchange_time
        if (tick.instrument != self.instrument or t.tzinfo is None or not tick.price > 0
                or tick.price == float("inf")
                or (received_at and t > received_at + timedelta(seconds=10))):
            self.stats["invalid"] += 1
            return []
        key = (t, tick.price, tick.cumulative_volume)
        if key in self._seen:
            self.stats["duplicate"] += 1
            return []
        self._seen[key] = None
        if len(self._seen) > self._dedupe_size:
            self._seen.popitem(last=False)
        spec = self.calendar.session_for(t.astimezone(IST).date())
        start = spec.bucket_start(t, self.timeframe) if spec else None
        if start is None:
            self.stats["invalid"] += 1
            return []
        if (self._last_emitted and start <= self._last_emitted) or (
                self._bar and start < self._bar.start):
            self.stats["late"] += 1  # a completed candle is immutable
            return []

        out: list[Candle] = []
        if self._bar and start > self._bar.start:
            out.append(self._finalise())
        self.stats["accepted"] += 1
        bar = self._bar
        if bar is None:
            self._record_missing(spec, start)
            partial = None
            origin = spec.open if self.timeframe is Timeframe.D1 else start
            if (self._connected_since and self._connected_since > origin + self.max_tick_gap) \
                    or t - origin > self.max_tick_gap:
                partial = "collection started after bar open"
            self._bar = _Bar(spec, start, spec.bar_close(start, self.timeframe), tick.price,
                             tick.price, tick.price, tick.price, t, t,
                             tick.cumulative_volume, tick.cumulative_volume, partial)
            return out
        if t - bar.last_time > self.max_tick_gap:
            bar.partial = f"tick gap of {(t - bar.last_time).seconds}s"
        bar.high, bar.low = max(bar.high, tick.price), min(bar.low, tick.price)
        if t >= bar.last_time:
            bar.close, bar.last_time, bar.vol_end = tick.price, t, tick.cumulative_volume
        if t < bar.first_time:
            bar.open, bar.first_time = tick.price, t
        return out

    def flush(self, now: datetime) -> list[Candle]:
        """Time-based completion when no further tick arrives."""
        if self._bar and now >= self._bar.close_at + self.grace:
            return [self._finalise()]
        return []

    def _finalise(self) -> Candle:
        bar, self._bar = self._bar, None
        end = min(bar.close_at, bar.spec.continuous_end)
        if end - bar.last_time > self.max_tick_gap and bar.start < bar.spec.continuous_end:
            bar.partial = bar.partial or "ticks stopped before bar close"
        volume = None
        if bar.vol_start is not None and bar.vol_end is not None:
            volume = max(bar.vol_end - bar.vol_start, 0.0)  # delta inside observed ticks
        self._last_emitted = bar.start
        if bar.partial:
            log_event(EventType.DATA_GAP_DETECTED, instrument=self.instrument.value,
                      timeframe=self.timeframe.value, timestamp=bar.start, source=self.source,
                      status="partial_candle", reason=bar.partial)
        return Candle(instrument=self.instrument, timeframe=self.timeframe, timestamp=bar.start,
                      open=bar.open, high=bar.high, low=bar.low, close=bar.close, volume=volume,
                      source=self.source, is_complete=bar.partial is None)

    def _record_missing(self, spec: SessionSpec, start: datetime) -> None:
        if self._last_emitted is None:
            return
        grid, day = [], self._last_emitted.astimezone(IST).date()
        while day <= spec.day:  # every session from the last emitted bar to this one
            s = self.calendar.session_for(day) if day != spec.day else spec
            if s:
                grid += s.required_grid(self.timeframe)
            day += timedelta(days=1)
        missing = [g for g in grid if self._last_emitted < g < start]
        if missing:
            gap = {"from": missing[0], "to": missing[-1], "count": len(missing)}
            self.gaps.append(gap)
            log_event(EventType.DATA_GAP_DETECTED, instrument=self.instrument.value,
                      timeframe=self.timeframe.value, timestamp=missing[0], source=self.source,
                      status="missing_candles", count=len(missing))
