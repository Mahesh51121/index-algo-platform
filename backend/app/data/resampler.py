"""Session-anchored resampling. A bucket is emitted only when every required source bar exists."""
import numpy as np
import pandas as pd

from app.core.enums import Timeframe
from app.data.calendar import ExchangeCalendar
from app.data.frames import make_frame, session_dates


def resample(df: pd.DataFrame, source: Timeframe, target: Timeframe,
             calendar: ExchangeCalendar) -> tuple[pd.DataFrame, list[str]]:
    """Returns (complete bars, ISO timestamps of buckets withheld as incomplete)."""
    source, target = Timeframe(source), Timeframe(target)
    if target.minutes <= source.minutes or (target is not Timeframe.D1
                                            and target.minutes % source.minutes):
        raise ValueError(f"cannot resample {source} to {target}")
    out, incomplete = [], []
    days = session_dates(df.index)
    for day in sorted(set(days)):
        part = df[days == day]
        spec = calendar.session_for_data(day)
        if spec is None:
            continue
        buckets = np.array([spec.bucket_start(t, target) for t in part.index.to_pydatetime()],
                           dtype=object)
        required = spec.required_grid(source)
        present = set(part.index.to_pydatetime())
        for start in sorted({b for b in buckets if b is not None}):
            close = spec.bar_close(start, target)
            needed = [t for t in required
                      if start <= t < close or (target is Timeframe.D1)]
            if any(t not in present for t in needed):
                incomplete.append(start.isoformat())
                continue
            grp = part[buckets == start]
            vol = grp["volume"].sum(min_count=len(grp))  # unknown if any constituent unknown
            out.append({"timestamp": start, "open": grp["open"].iloc[0],
                        "high": grp["high"].max(), "low": grp["low"].min(),
                        "close": grp["close"].iloc[-1], "volume": vol})
    frame = pd.DataFrame(out, columns=["timestamp", "open", "high", "low", "close", "volume"])
    return make_frame(frame, df.attrs.get("instrument", ""), target.value), incomplete
