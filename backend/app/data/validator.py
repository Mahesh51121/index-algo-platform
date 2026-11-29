"""OHLCV validation and provider-convention normalisation. Rejects; never repairs or invents."""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.core.constants import IST, UTC
from app.core.enums import Timeframe
from app.data.calendar import ExchangeCalendar
from app.data.frames import make_frame


@dataclass
class ValidationReport:
    accepted: pd.DataFrame
    rejected: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def reasons(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.rejected:
            out[r["reason"]] = out.get(r["reason"], 0) + 1
        return out


def validate_candles(raw: pd.DataFrame, instrument: str, timeframe: Timeframe,
                     calendar: ExchangeCalendar, naive_tz: str = "Asia/Kolkata",
                     ) -> ValidationReport:
    missing_cols = {"timestamp", "open", "high", "low", "close"} - set(raw.columns)
    if missing_cols:
        raise ValueError(f"missing columns: {sorted(missing_cols)}")
    timeframe = Timeframe(timeframe)
    rejected: list[dict] = []
    warnings: list[str] = []
    rows: list[dict] = []
    unverified: set[int] = set()

    for pos, rec in enumerate(raw.to_dict("records")):
        def reject(reason: str, pos=pos, rec=rec):
            rejected.append({"row": pos, "timestamp": str(rec.get("timestamp")),
                             "reason": reason})
        try:
            ts = pd.Timestamp(rec["timestamp"])
            if pd.isna(ts):
                raise ValueError
            ts = ts.tz_localize(naive_tz) if ts.tzinfo is None else ts
            ts = ts.tz_convert(UTC).to_pydatetime()
        except (ValueError, TypeError):
            reject("bad_timestamp")
            continue
        try:
            o, h, l, c = (float(rec[k]) for k in ("open", "high", "low", "close"))
            v = rec.get("volume")
            v = np.nan if v is None or v == "" else float(v)
        except (ValueError, TypeError):
            reject("non_numeric")
            continue
        if not all(np.isfinite([o, h, l, c])) or min(o, h, l, c) <= 0:
            reject("non_positive_or_non_finite_price")
            continue
        if h < max(o, c, l) or l > min(o, c):
            reject("ohlc_inconsistent")
            continue
        if not np.isnan(v) and (v < 0 or not np.isfinite(v)):
            reject("negative_or_infinite_volume")
            continue
        day = ts.astimezone(IST).date()
        spec = calendar.session_for_data(day)
        if spec is None:
            reject("non_trading_day")
            continue
        if not spec.verified:
            unverified.add(day.year)
        if timeframe is Timeframe.D1:
            ts = spec.open  # providers stamp daily bars at midnight; normalise to session open
        elif spec.bucket_start(ts, timeframe) is None:
            reject("outside_session")
            continue
        elif spec.bucket_start(ts, timeframe) != ts:
            reject("misaligned_timestamp")
            continue
        rows.append({"timestamp": ts, "open": o, "high": h, "low": l, "close": c,
                     "volume": v, "_row": pos})

    frame = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close",
                                        "volume", "_row"])
    if len(frame):
        if not frame["timestamp"].is_monotonic_increasing:
            warnings.append("input was out of chronological order; sorted")
        drop: set[int] = set()
        for ts, grp in frame[frame.duplicated("timestamp", keep=False)].groupby("timestamp"):
            same = len(grp[["open", "high", "low", "close", "volume"]].drop_duplicates()) == 1
            losers = grp.iloc[1:] if same else grp  # conflicting duplicates: trust neither
            drop.update(losers["_row"])
            rejected += [{"row": int(r), "timestamp": str(ts),
                          "reason": "duplicate" if same else "conflicting_duplicate"}
                         for r in losers["_row"]]
        frame = frame[~frame["_row"].isin(drop)]
    if unverified:
        warnings.append(f"exchange calendar unverified for years {sorted(unverified)}: holidays "
                        "and special sessions cannot be checked")
    return ValidationReport(make_frame(frame.drop(columns="_row"), instrument, timeframe.value),
                            rejected, warnings)
