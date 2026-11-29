from datetime import date

import pytest

from app.backtesting.engine import BacktestConfig
from app.backtesting.walk_forward import (Period, SplitSpec, coverage, run_splits,
                                          select_parameters, walk_forward)
from tests.synthetic import random_candles

SPLITS = SplitSpec(training=Period(start=date(2026, 1, 1), end=date(2026, 6, 30)),
                   validation=Period(start=date(2026, 7, 1), end=date(2026, 9, 30)),
                   test=Period(start=date(2026, 10, 1), end=date(2026, 11, 27)))
BASE = BacktestConfig(timeframe="1h", strategies=["STR-01", "STR-05"], patterns=[],
                      candlesticks=[], signal_source="STR-01", per_source_breakdown=False)
GRID = {"STR-01": {"fast": [5, 9, 13], "slow": [21, 34]}}


@pytest.fixture(scope="module")
def data(calendar):
    return random_candles(calendar, date(2026, 1, 1), date(2026, 11, 27), tf="1h", seed=51)


def test_coverage_reports_missing_data_instead_of_inventing_it(calendar, data):
    ok = coverage(data, SPLITS.training, calendar, today=date(2026, 11, 29))
    assert ok["available"] and ok["calendar_verified"]
    gone = coverage(data, Period(start=date(2021, 1, 1), end=date(2023, 12, 31)), calendar)
    assert not gone["available"] and gone["reason"] == "no data"
    assert not gone["calendar_verified"]
    holed = data[(data.index.month != 8)]
    assert not coverage(holed, SPLITS.validation, calendar)["available"]


def test_unavailable_splits_stop_without_results(calendar, data):
    report = run_splits(BASE, data, GRID, SplitSpec(), warmup_bars=200, calendar=calendar,
                        today=date(2026, 11, 29))
    assert report["status"].startswith("unavailable") and report["test"] is None


def test_no_test_data_leaks_into_selection(calendar, data):
    """Mandatory test 10."""
    clean = run_splits(BASE, data, GRID, SPLITS, warmup_bars=200, min_trades=3,
                       calendar=calendar, today=date(2026, 11, 29))
    assert clean["status"] == "complete", clean["status"]
    tampered = data.copy()
    late = tampered.index >= "2026-10-01"
    tampered.loc[late, ["open", "high", "low", "close"]] *= 1.5   # wildly different test data
    dirty = run_splits(BASE, tampered, GRID, SPLITS, warmup_bars=200, min_trades=3,
                       calendar=calendar, today=date(2026, 11, 29))
    assert dirty["selection"] == clean["selection"]
    assert dirty["test"]["params_hash"] == clean["test"]["params_hash"]
    assert dirty["test"]["metrics"] != clean["test"]["metrics"]


def test_robustness_verdict_present(calendar, data):
    before = data[data.index < "2026-10-01"]
    sel = select_parameters(BASE, GRID, (before, SPLITS.training), (before, SPLITS.validation),
                            200, min_trades=3, calendar=calendar)
    assert sel["robustness"]["combinations"] == 6
    assert sel["verdict"].startswith(("robust", "fragile"))
    assert 0 <= sel["robustness"]["share_positive"] <= 1


def test_walk_forward_folds_are_chronological(calendar, data):
    out = walk_forward(BASE, data, {"STR-01": {"fast": [5, 9]}}, train_months=4, test_months=2,
                       warmup_bars=200, min_trades=2, calendar=calendar)
    assert out["folds"]
    for f in out["folds"]:
        assert f["train"]["end"] < f["test"]["start"]
