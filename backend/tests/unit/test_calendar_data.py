from datetime import date, datetime

import pandas as pd
import pytest

from app.core.constants import IST
from app.core.exceptions import CalendarCoverageError
from app.data.providers.csv_provider import read_csv
from app.data.resampler import resample
from app.data.session_manager import check_readiness, find_gaps
from app.data.validator import validate_candles
from tests.synthetic import random_candles


def ist(*a):
    return datetime(*a, tzinfo=IST)


def test_weekends_and_holidays_are_not_sessions(calendar):
    """Mandatory tests 11 and 12."""
    assert calendar.session_for(date(2026, 11, 28)) is None  # Saturday
    for holiday in (date(2026, 1, 15), date(2026, 11, 24), date(2026, 12, 25)):
        assert calendar.session_for(holiday) is None
    days = [s.day for s in calendar.sessions_between(date(2026, 1, 1), date(2026, 12, 31))]
    assert not set(days) & set(calendar.holidays)
    assert all(d.weekday() < 5 or d in calendar.special for d in days)


def test_last_14_sessions_are_trading_days_not_calendar_days(calendar):
    specs = calendar.last_completed_sessions(ist(2026, 11, 29, 14), 14)
    assert len(specs) == 14 and specs[-1].day == date(2026, 11, 27)
    assert specs[0].day == date(2026, 11, 8)
    assert {date(2026, 11, 10), date(2026, 11, 24)}.isdisjoint({s.day for s in specs})
    assert date(2026, 11, 8) in {s.day for s in specs}  # Muhurat counts as a special session


def test_uncovered_year_fails_closed(calendar):
    with pytest.raises(CalendarCoverageError):
        calendar.session_for(date(2027, 1, 4))
    assert calendar.session_for_data(date(2023, 1, 4)).verified is False


@pytest.mark.parametrize("day,count,last", [
    (date(2026, 7, 31), 75, "15:25"),  # before closing auction
    (date(2026, 8, 3), 72, "15:10"),   # auction regime: continuous ends 15:15
    (date(2026, 12, 7), 75, "15:25"),  # revised regime
])
def test_session_hours_are_date_effective(calendar, day, count, last):
    g = calendar.session_for(day).required_grid("5m")
    assert len(g) == count and g[-1].astimezone(IST).strftime("%H:%M") == last


def test_special_sessions(calendar):
    muhurat = calendar.session_for(date(2026, 11, 8))
    assert muhurat.kind == "special" and muhurat.open == ist(2026, 11, 8, 14, 20)
    assert calendar.session_for(date(2026, 2, 1)).kind == "special"


def raw(*rows):
    return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])


def test_validator_rejects_bad_rows(calendar):
    report = validate_candles(raw(
        ("2026-03-02 09:15", 100, 101, 99, 100, 0),
        ("2026-03-02 09:20", 100, 99, 98, 100, 0),     # high < open
        ("2026-03-02 09:25", 100, 101, 99, -1, 0),
        ("2026-03-02 09:27", 100, 101, 99, 100, 0),    # misaligned
        ("2026-03-02 16:00", 100, 101, 99, 100, 0),    # outside session
        ("2026-03-07 09:15", 100, 101, 99, 100, 0),    # Saturday
        ("2026-03-03 09:15", 100, 101, 99, 100, 0),    # Holi
        ("2026-03-02 09:30", 100, 101, 99, 100, 0),
        ("2026-03-02 09:30", 100, 101, 99, 100, 0),    # identical duplicate
        ("2026-03-02 09:35", 100, 101, 99, 100, 0),
        ("2026-03-02 09:35", 100, 105, 99, 104, 0),    # conflicting: both rejected
        ("not a time", 100, 101, 99, 100, 0),
    ), "NIFTY", "5m", calendar)
    assert len(report.accepted) == 2
    assert report.reasons == {"ohlc_inconsistent": 1, "non_positive_or_non_finite_price": 1,
                              "misaligned_timestamp": 1, "outside_session": 1,
                              "non_trading_day": 2, "duplicate": 1,
                              "conflicting_duplicate": 2, "bad_timestamp": 1}
    assert str(report.accepted.index.tz) == "UTC"
    assert report.accepted.index[0] == pd.Timestamp("2026-03-02T03:45Z")


def test_daily_bars_are_normalised_to_session_open(calendar):
    report = validate_candles(raw(("2026-03-02", 100, 101, 99, 100, 0)), "NIFTY", "1d", calendar)
    assert report.accepted.index[0] == pd.Timestamp("2026-03-02T03:45Z")


def test_csv_aliases(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("Date,Time,Open,High,Low,Close\n2026-03-02,09:15,1,2,1,2\n")
    assert read_csv(p)["timestamp"][0] == "2026-03-02 09:15"


def test_resample_matches_manual_and_withholds_incomplete(calendar):
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 11), tf="5m")
    out, incomplete = resample(df, "5m", "15m", calendar)
    assert not incomplete and len(out) == 3 * 25
    first = df.iloc[:3]
    assert out.iloc[0].tolist() == pytest.approx(
        [first.open.iloc[0], first.high.max(), first.low.min(), first.close.iloc[-1],
         first.volume.sum()])
    out2, incomplete2 = resample(df.drop(df.index[1]), "5m", "15m", calendar)
    assert len(out2) == len(out) - 1 and len(incomplete2) == 1
    daily, _ = resample(df, "5m", "1d", calendar)
    assert len(daily) == 3
    hourly, _ = resample(df, "5m", "1h", calendar)
    assert hourly.index[6] == pd.Timestamp("2026-03-09T09:45Z")  # 15:15 IST short bar


def test_overnight_gap_is_preserved(calendar):
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 11), tf="15m")
    assert len(df) == 75 and not find_gaps(df, "15m", calendar)


def test_gap_detection_includes_whole_missing_day(calendar):
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 11))
    df = df[df.index.tz_convert(IST).date != date(2026, 3, 10)]
    gaps = find_gaps(df, "15m", calendar)
    assert [(g.day, g.actual) for g in gaps] == [(date(2026, 3, 10), 0)]


def test_readiness_requires_14_complete_sessions(calendar):
    """Mandatory tests 13 and 14."""
    now = ist(2026, 11, 29, 14)
    full = random_candles(calendar, date(2026, 11, 6), date(2026, 11, 27))
    ok = check_readiness(full, "15m", calendar, now)
    assert ok.ready and ok.complete_sessions == 14
    short = random_candles(calendar, date(2026, 11, 9), date(2026, 11, 27))
    assert not check_readiness(short, "15m", calendar, now).ready
    holed = full.drop(full.index[100])
    assert check_readiness(holed, "15m", calendar, now).complete_sessions == 13
    warm = check_readiness(full, "15m", calendar, now, warmup_bars=10_000)
    assert not warm.ready and "warm-up" in warm.reasons[0]
    assert not check_readiness(full, "15m", calendar, ist(2027, 1, 20, 10)).ready
    # asking for fewer than 14 does not weaken the gate
    assert check_readiness(full, "15m", calendar, now, min_sessions=2).required_sessions == 14
