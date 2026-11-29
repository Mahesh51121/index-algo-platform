"""Chronological validation: fixed train/validation/test splits and rolling walk-forward.

Leakage rules enforced by construction:
* parameter selection only ever receives training and validation slices;
* the test split is evaluated once, with parameters frozen (and hashed) beforehand;
* every evaluation window may use EARLIER bars for indicator warm-up, never later ones.
"""
import hashlib
import itertools
import json
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.backtesting.engine import BacktestConfig, BacktestEngine
from app.backtesting.metrics import compute_metrics
from app.core.constants import IST
from app.data.calendar import ExchangeCalendar, default_calendar
from app.data.frames import session_dates


class Period(BaseModel):
    start: date
    end: date


class SplitSpec(BaseModel):
    training: Period = Period(start=date(2021, 1, 1), end=date(2023, 12, 31))
    validation: Period = Period(start=date(2024, 1, 1), end=date(2024, 12, 31))
    test: Period = Period(start=date(2025, 1, 1), end=date(2026, 12, 31))
    min_coverage: float = Field(0.95, gt=0, le=1)


MAX_COMBINATIONS = 200


class ValidationSpec(BaseModel):
    """A validation job: parameter grid plus either the fixed splits or rolling folds."""
    method: Literal["splits", "rolling"] = "splits"
    grid: dict[str, dict[str, list]]
    splits: SplitSpec = SplitSpec()
    train_months: int = Field(12, ge=1, le=60)
    test_months: int = Field(3, ge=1, le=24)
    objective: Literal["expectancy_r", "net_pnl", "profit_factor", "sharpe"] = "expectancy_r"
    min_trades: int = Field(20, ge=1, le=10_000)
    warmup_bars: int = Field(600, ge=0, le=20_000)

    @model_validator(mode="after")
    def _check(self):
        from app.strategies.registry import registry
        if not self.grid:
            raise ValueError("grid must name at least one strategy parameter")
        for sid, params in self.grid.items():
            if sid not in registry.ids():
                raise ValueError(f"unknown strategy {sid}")
            if not params or any(not isinstance(v, list) or not v for v in params.values()):
                raise ValueError(f"{sid}: every parameter needs a non-empty list of values")
            for p, values in params.items():
                if len(set(map(str, values))) != len(values):
                    raise ValueError(f"{sid}.{p}: duplicate values")
        n = 1
        for params in self.grid.values():
            for values in params.values():
                n *= len(values)
        if n > MAX_COMBINATIONS:
            raise ValueError(f"{n} parameter combinations; the limit is {MAX_COMBINATIONS}")
        s = self.splits
        if not (s.training.start <= s.training.end < s.validation.start <= s.validation.end
                < s.test.start <= s.test.end):
            raise ValueError("splits must be chronological and non-overlapping")
        return self


def run_validation(base: BacktestConfig, spec: ValidationSpec, df: pd.DataFrame,
                   benchmark: pd.DataFrame | None = None,
                   calendar: ExchangeCalendar | None = None, today: date | None = None) -> dict:
    # Strategies in the grid must take part in the signal, or the grid would change nothing.
    strategies = sorted(set(base.strategies or []) | set(spec.grid)) if base.strategies else None
    cfg = base.model_copy(update={"strategies": strategies}) if strategies else base
    if spec.method == "splits":
        report = run_splits(cfg, df, spec.grid, spec.splits, spec.warmup_bars, spec.objective,
                            spec.min_trades, benchmark, calendar, today)
    else:
        report = walk_forward(cfg, df, spec.grid, spec.train_months, spec.test_months,
                              spec.warmup_bars, spec.objective, spec.min_trades, benchmark,
                              calendar)
    return {"method": spec.method, "objective": spec.objective, **report}


def _ts(d: date, end=False) -> pd.Timestamp:
    t = datetime.combine(d, time(23, 59, 59) if end else time(0), IST)
    return pd.Timestamp(t)


def coverage(df: pd.DataFrame, period: Period, calendar: ExchangeCalendar,
             min_coverage: float = 0.95, today: date | None = None) -> dict:
    """Is there complete-enough data for a period? Never fills gaps."""
    end = min(period.end, today or date.today())
    expected, verified = 0, True
    day = period.start
    while day <= end:
        if calendar.is_covered(day):
            expected += calendar.session_for(day) is not None
        else:
            verified = False
            expected += day.weekday() < 5  # upper bound: holidays unknown for this year
        day += timedelta(days=1)
    part = df[(df.index >= _ts(period.start)) & (df.index <= _ts(end, True))]
    have = len(set(session_dates(part.index))) if len(part) else 0
    ratio = have / expected if expected else 0.0
    threshold = min_coverage * (0.94 if not verified else 1.0)  # ~15 holidays a year
    ok = expected > 0 and ratio >= threshold
    return {"start": period.start.isoformat(), "end": end.isoformat(), "available": ok,
            "expected_sessions": expected, "sessions_with_data": have,
            "coverage": round(ratio, 4), "calendar_verified": verified,
            "reason": None if ok else ("no data" if not have else
                                       f"only {have} of ~{expected} sessions have data")}


def slice_with_warmup(df: pd.DataFrame, period: Period, warmup_bars: int) -> pd.DataFrame:
    start = df.index.searchsorted(_ts(period.start))
    stop = df.index.searchsorted(_ts(period.end, True), side="right")
    return df.iloc[max(0, start - warmup_bars):stop]


def evaluate(cfg: BacktestConfig, df: pd.DataFrame, period: Period, warmup_bars: int,
             benchmark: pd.DataFrame | None = None, calendar=None) -> dict:
    """Metrics for trades ENTERED inside the period (earlier bars only warm up indicators)."""
    part = slice_with_warmup(df, period, warmup_bars)
    bench = benchmark.reindex(part.index) if benchmark is not None else None
    if bench is not None and bench.close.isna().all():
        bench = None
    run = BacktestEngine(cfg.model_copy(update={"per_source_breakdown": False}),
                         calendar).run(part, bench)
    start = _ts(period.start)
    trades = [t for t in run.main.trades if t["entry_time"] >= start]
    # Realised equity on every bar of the period, starting at the initial capital, so the
    # starting point counts as a peak and daily returns exist for every session.
    bars = part.index[part.index >= start]
    pnl = pd.Series([t["net_pnl"] for t in trades],
                    index=pd.DatetimeIndex([t["exit_time"] for t in trades]), dtype=float)
    realised = pnl.groupby(level=0).sum().cumsum().reindex(bars.union(pnl.index)).ffill()
    equity = (cfg.initial_capital + realised.fillna(0.0)).reindex(bars).ffill()
    if equity.empty:
        equity = pd.Series([cfg.initial_capital], index=[start])
    elif len(pnl) and pnl.index.max() > bars[-1]:
        equity.iloc[-1] = cfg.initial_capital + pnl.sum()
    equity = pd.concat([pd.Series([cfg.initial_capital], index=[bars[0] - pd.Timedelta(
        seconds=1)] if len(bars) else [start]), equity])
    return compute_metrics(trades, equity, cfg.initial_capital)


def objective(metrics: dict, name: str) -> float | None:
    value = {"expectancy_r": metrics.get("average_r_multiple"),
             "net_pnl": metrics.get("net_pnl"),
             "profit_factor": metrics.get("profit_factor"),
             "sharpe": metrics.get("sharpe_ratio")}[name]
    return None if value is None else float(value)


def _combos(grid: dict[str, dict[str, list]]) -> list[dict[str, dict]]:
    keys = [(sid, p) for sid in sorted(grid) for p in sorted(grid[sid])]
    out = []
    for values in itertools.product(*(grid[s][p] for s, p in keys)):
        params: dict[str, dict] = {}
        for (sid, p), v in zip(keys, values):
            params.setdefault(sid, {})[p] = v
        out.append(params)
    return out


def params_hash(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


def select_parameters(base: BacktestConfig, grid: dict[str, dict[str, list]],
                      train: tuple[pd.DataFrame, Period], valid: tuple[pd.DataFrame, Period],
                      warmup_bars: int, objective_name: str = "expectancy_r",
                      min_trades: int = 20, benchmark: pd.DataFrame | None = None,
                      calendar=None) -> dict:
    """Grid search on TRAINING, choice on VALIDATION. Never sees the test split."""
    rows = []
    for params in _combos(grid):
        merged = {**base.strategy_params}
        for sid, p in params.items():
            merged[sid] = {**merged.get(sid, {}), **p}
        cfg = base.model_copy(update={"strategy_params": merged})
        BacktestConfig.model_validate(cfg.model_dump())  # parameter validity
        tm = evaluate(cfg, train[0], train[1], warmup_bars, benchmark, calendar)
        vm = evaluate(cfg, valid[0], valid[1], warmup_bars, benchmark, calendar)
        rows.append({"params": params, "train": tm, "validation": vm,
                     "train_score": objective(tm, objective_name),
                     "validation_score": objective(vm, objective_name),
                     "eligible": (tm["total_trades"] or 0) >= min_trades
                     and (vm["total_trades"] or 0) >= min_trades})
    eligible = [r for r in rows if r["eligible"] and r["validation_score"] is not None]
    if not eligible:
        return {"selected": None, "verdict": "insufficient trades", "candidates": rows,
                "robustness": None}
    best = max(eligible, key=lambda r: (r["validation_score"], r["train_score"] or -np.inf))
    scores = np.array([r["validation_score"] for r in eligible])
    neighbours = [r for r in eligible if r is not best and _one_step(r["params"], best["params"],
                                                                     grid)]
    n_scores = [r["validation_score"] for r in neighbours]
    robustness = {"combinations": len(rows), "eligible": len(eligible),
                  "share_positive": float(np.mean(scores > 0)),
                  "median_score": float(np.median(scores)),
                  "best_score": float(best["validation_score"]),
                  "neighbour_median": float(np.median(n_scores)) if n_scores else None,
                  "train_validation_gap": float((best["train_score"] or 0)
                                                - best["validation_score"])}
    robust = (robustness["share_positive"] >= 0.5 and best["validation_score"] > 0
              and (robustness["neighbour_median"] is None or robustness["neighbour_median"] > 0))
    return {"selected": best["params"], "params_hash": params_hash(best["params"]),
            "verdict": "robust" if robust else "fragile: performance depends on one "
                       "parameter combination or is not positive across neighbours",
            "robustness": robustness, "candidates": rows}


def _one_step(a: dict, b: dict, grid: dict) -> bool:
    diffs = 0
    for sid in grid:
        for p, values in grid[sid].items():
            ia, ib = values.index(a[sid][p]), values.index(b[sid][p])
            if ia != ib:
                if abs(ia - ib) > 1:
                    return False
                diffs += 1
    return diffs == 1


def run_splits(base: BacktestConfig, df: pd.DataFrame, grid: dict[str, dict[str, list]],
               splits: SplitSpec | None = None, warmup_bars: int = 600,
               objective_name: str = "expectancy_r", min_trades: int = 20,
               benchmark: pd.DataFrame | None = None, calendar: ExchangeCalendar | None = None,
               today: date | None = None) -> dict:
    splits = splits or SplitSpec()
    calendar = calendar or default_calendar()
    cov = {name: coverage(df, getattr(splits, name), calendar, splits.min_coverage, today)
           for name in ("training", "validation", "test")}
    report = {"coverage": cov, "selection": None, "test": None}
    if not (cov["training"]["available"] and cov["validation"]["available"]):
        report["status"] = "unavailable: training/validation data incomplete; nothing fabricated"
        return report
    # The test period's rows are removed BEFORE selection runs.
    before_test = df[df.index < _ts(splits.test.start)]
    bench_before = benchmark[benchmark.index < _ts(splits.test.start)] \
        if benchmark is not None else None
    selection = select_parameters(base, grid, (before_test, splits.training),
                                  (before_test, splits.validation), warmup_bars, objective_name,
                                  min_trades, bench_before, calendar)
    report["selection"] = {k: v for k, v in selection.items() if k != "candidates"}
    report["selection"]["candidates"] = [
        {"params": r["params"], "train_score": r["train_score"],
         "validation_score": r["validation_score"], "eligible": r["eligible"]}
        for r in selection["candidates"]]
    if selection["selected"] is None:
        report["status"] = "no eligible parameter set"
        return report
    if not cov["test"]["available"]:
        report["status"] = "test data unavailable; parameters frozen but not evaluated"
        return report
    merged = {**base.strategy_params}
    for sid, p in selection["selected"].items():
        merged[sid] = {**merged.get(sid, {}), **p}
    frozen = base.model_copy(update={"strategy_params": merged})
    report["test"] = {"params_hash": selection["params_hash"],
                      "metrics": evaluate(frozen, df, splits.test, warmup_bars, benchmark,
                                          calendar)}
    report["status"] = "complete"
    return report


def walk_forward(base: BacktestConfig, df: pd.DataFrame, grid: dict[str, dict[str, list]],
                 train_months: int = 12, test_months: int = 3, warmup_bars: int = 600,
                 objective_name: str = "expectancy_r", min_trades: int = 10,
                 benchmark: pd.DataFrame | None = None, calendar=None) -> dict:
    """Rolling folds: choose on months [k, k+train), evaluate out-of-sample on the next block."""
    if df.empty:
        return {"folds": [], "status": "no data"}
    first = df.index[0].tz_convert(IST).date().replace(day=1)
    last = df.index[-1].tz_convert(IST).date()
    folds, k = [], 0
    while True:
        t0 = (pd.Timestamp(first) + pd.DateOffset(months=k * test_months)).date()
        t1 = (pd.Timestamp(t0) + pd.DateOffset(months=train_months)).date()
        t2 = (pd.Timestamp(t1) + pd.DateOffset(months=test_months)).date()
        if t1 > last:
            break
        train_p = Period(start=t0, end=t1 - timedelta(days=1))
        oos_p = Period(start=t1, end=min(t2 - timedelta(days=1), last))
        visible = df[df.index < _ts(t1)]
        best, best_score = None, None
        for params in _combos(grid):
            merged = {**base.strategy_params, **{s: {**base.strategy_params.get(s, {}), **p}
                                                 for s, p in params.items()}}
            m = evaluate(base.model_copy(update={"strategy_params": merged}), visible, train_p,
                         warmup_bars, benchmark, calendar)
            score = objective(m, objective_name)
            if (m["total_trades"] or 0) >= min_trades and score is not None and (
                    best_score is None or score > best_score):
                best, best_score = merged, score
        fold = {"train": train_p.model_dump(mode="json"), "test": oos_p.model_dump(mode="json"),
                "selected": best, "in_sample_score": best_score}
        if best is not None:
            om = evaluate(base.model_copy(update={"strategy_params": best}), df, oos_p,
                          warmup_bars, benchmark, calendar)
            fold["out_of_sample"] = om
            fold["out_of_sample_score"] = objective(om, objective_name)
        folds.append(fold)
        k += 1
        if t2 > last:
            break
    scored = [f["out_of_sample_score"] for f in folds if f.get("out_of_sample_score") is not None]
    return {"folds": folds, "status": "complete" if folds else "not enough data",
            "out_of_sample_mean": float(np.mean(scored)) if scored else None,
            "folds_positive": int(sum(s > 0 for s in scored))}
