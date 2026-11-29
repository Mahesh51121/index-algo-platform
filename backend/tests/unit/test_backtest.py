from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.backtesting.costs import CostConfig, charges
from app.backtesting.engine import BacktestConfig, BacktestEngine
from app.backtesting.event_loop import SignalArrays, Simulation, build_market
from app.backtesting.metrics import compute_metrics
from app.data.frames import make_frame
from app.risk.validation import RiskConfig
from tests.synthetic import grid, random_candles

FREE = CostConfig(preset="zero", slippage_bps=0)


def frame(cal, rows, tf="1d", start=date(2026, 3, 9)):
    times = grid(cal, start, date(2026, 12, 31), tf)[:len(rows)]
    o, h, l, c = zip(*rows)
    return make_frame(pd.DataFrame({"timestamp": times, "open": o, "high": h, "low": l,
                                    "close": c, "volume": np.nan}), "NIFTY", tf)


def simulate(cal, df, actions, *, risk=None, costs=FREE, intraday=False, exits=None,
             stops=None, sub=None, opposite="exit", tf="1d", capital=1_000_000):
    n = len(df)
    act = np.zeros(n)
    for i, d in actions.items():
        act[i] = d
    risk = risk or RiskConfig(stop={"method": "strategy", "fallback_to_atr": True,
                                    "buffer_atr": 0, "min_risk_atr": 0.01},
                              trailing={"methods": []},
                              targets={"rr": [2], "exit_fractions": [1]})
    st = np.full(n, np.nan)
    for i, v in (stops or {}).items():
        st[i] = v
    none = np.zeros(n, bool)
    sig = SignalArrays("test", act, exits if exits is not None else none, none, st, st)
    sim = Simulation(build_market(df, cal, risk, tf), sig, risk, costs, capital, intraday,
                     exits is not None, opposite, sub)
    sim.run()
    return sim


TREND = [(100 + i, 101 + i, 99.5 + i, 100.8 + i) for i in range(30)]  # ATR ~1.5


def test_entry_is_next_bar_open_and_never_from_signal_bar(calendar):
    """Mandatory test 4: decisions use completed bars; fills happen on a later bar."""
    sim = simulate(calendar, frame(calendar, TREND), {20: 1}, stops={20: 117})
    (t,) = sim.trades
    assert t["entry_bar"] == 21 and t["entry_price"] == TREND[21][0]
    assert t["entry_time"] > t["signal_time"]


def test_duplicate_signals_create_one_trade(calendar):
    """Mandatory test 2: repeated signals never stack entries."""
    sim = simulate(calendar, frame(calendar, TREND), {18: 1, 19: 1, 20: 1, 21: 1},
                   stops={i: 116 + i - 18 for i in range(18, 22)})
    assert len(sim.trades) == 1
    reasons = [e["payload"]["reason"] for e in sim.events if e["event_type"] == "SIGNAL_REJECTED"]
    assert reasons.count("position or order already open") == 3


def test_invalid_initial_stop_prevents_entry(calendar):
    """Mandatory test 5: a gap through the planned stop invalidates the entry."""
    rows = list(TREND)
    rows[21] = (95, 96, 94, 95.5)  # opens below the strategy stop of 117
    risk = RiskConfig(stop={"method": "strategy", "fallback_to_atr": False, "buffer_atr": 0},
                      trailing={"methods": []})
    sim = simulate(calendar, frame(calendar, rows), {20: 1}, stops={20: 117}, risk=risk)
    assert sim.trades == []
    (rej,) = [e for e in sim.events if e["event_type"] == "SIGNAL_REJECTED"]
    assert "invalid initial SL" in rej["payload"]["reason"]


def test_overnight_gap_pnl_is_exact(calendar):
    """Mandatory test 8: a swing position gapping through its stop exits at the open."""
    rows = [(100, 101, 99, 100.5)] * 20 + [(100.5, 101, 100, 100.8), (101, 101.5, 100.2, 101),
                                           (95, 96, 94, 95.5)]
    costs = CostConfig(slippage_bps=5)
    sim = simulate(calendar, frame(calendar, rows), {20: 1}, stops={20: 99.5}, costs=costs)
    (t,) = sim.trades
    entry = 101 * (1 + 5e-4)
    exit_ = 95 * (1 - 5e-4)
    qty = t["quantity"]
    expected = (exit_ - entry) * qty - charges(1, entry, qty, costs)["total"] - \
        charges(-1, exit_, qty, costs)["total"]
    assert t["exit_reason"] == "stop_gap" and t["exit_price"] == pytest.approx(exit_)
    assert t["net_pnl"] == pytest.approx(expected)
    assert sim.cash == pytest.approx(1_000_000 + expected)


def test_intraday_positions_are_flat_before_the_overnight_gap(calendar):
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 3, 11), tf="15m", seed=2)
    df.iloc[25, :4] = df.iloc[25, :4] * 0.95          # gap down at next session open
    df.iloc[25, 1] = df.iloc[25, [0, 3]].max() + 1
    sim = simulate(calendar, df, {20: 1}, intraday=True, tf="15m",
                   stops={20: float(df.low.iloc[20] - 30)})
    (t,) = sim.trades
    assert t["exit_reason"] == "session_close" and t["exit_bar"] == 24


def test_ambiguous_bar_assumes_stop_unless_lower_timeframe_says_otherwise(calendar):
    rows = list(TREND[:22]) + [(121.5, 130, 116, 121)]  # touches stop 117 and target 129
    df = frame(calendar, rows)
    sim = simulate(calendar, df, {20: 1}, stops={20: 117})
    assert sim.trades[0]["exit_reason"] == "stop_ambiguous_bar"
    sub = pd.DataFrame({"open": [121.5, 124], "high": [129.5, 124.5], "low": [121, 116],
                        "close": [124, 117]},
                       index=pd.DatetimeIndex([df.index[22], df.index[22] + pd.Timedelta("1h")]))
    sim = simulate(calendar, df, {20: 1}, stops={20: 117}, sub={22: sub})
    assert sim.trades[0]["exit_reason"] == "target_1"


def test_partial_targets_breakeven_and_event_history(calendar):
    risk = RiskConfig(stop={"method": "strategy", "buffer_atr": 0},
                      targets={"rr": [1, 2], "exit_fractions": [0.5, 0.5]},
                      trailing={"methods": ["breakeven"], "breakeven_trigger_r": 1})
    rows = list(TREND[:21]) + [(121, 124, 120.5, 123.5), (123.5, 123.8, 120.5, 121)]
    sim = simulate(calendar, frame(calendar, rows), {20: 1}, stops={20: 118}, risk=risk)
    (t,) = sim.trades
    assert [leg["reason"] for leg in t["legs"]] == ["target_1", "stop"]
    assert t["legs"][1]["price"] == pytest.approx(121)  # stop moved to entry after T1
    kinds = [e["event_type"] + ("_PARTIAL" if e["payload"].get("partial") else "")
             for e in sim.events]
    assert kinds.index("TARGET_REACHED") < kinds.index("SIMULATED_EXIT_PARTIAL") < \
        kinds.index("SL_UPDATED") < kinds.index("SIMULATED_EXIT")


@pytest.mark.parametrize("method,expected_bar,expected_price", [
    ("breakout", 21, 121.075), ("pullback", 22, 120.05), ("reference", 21, 121.0)])
def test_entry_methods(calendar, method, expected_bar, expected_price):
    rows = list(TREND[:21]) + [(121, 122, 120.6, 121.5), (121.5, 121.8, 120, 121),
                               (121, 125, 120.9, 124)]
    risk = RiskConfig(entry={"method": method, "breakout_buffer_atr": 0.05,
                             "pullback_atr": 0.5, "valid_bars": 3},
                      stop={"method": "atr"}, trailing={"methods": []})
    sim = simulate(calendar, frame(calendar, rows), {20: 1}, risk=risk)
    entry = next(e for e in sim.events if e["event_type"] == "SIMULATED_ENTRY")
    atr = build_market(frame(calendar, rows), calendar, risk, "1d").atr[20]
    want = {"breakout": 121.0 + 0.05 * atr, "pullback": 120.8 - 0.5 * atr,
            "reference": 120.8}[method]
    assert entry["bar"] == expected_bar or method == "reference"
    assert entry["payload"]["price"] == pytest.approx(
        max(want, rows[entry["bar"]][0]) if method == "breakout" else
        min(want, rows[entry["bar"]][0]), abs=1e-3)


def test_confirmation_entry_waits_one_bar(calendar):
    risk = RiskConfig(entry={"method": "confirmation"}, stop={"method": "atr"},
                      trailing={"methods": []})
    up = simulate(calendar, frame(calendar, TREND), {20: 1}, risk=risk)
    assert up.trades[0]["entry_bar"] == 22
    rows = list(TREND[:21]) + [(121, 121.2, 119, 119.5)] + list(TREND[22:])
    down = simulate(calendar, frame(calendar, rows), {20: 1}, risk=risk)
    assert not down.trades


def test_stop_never_loosens_in_full_backtests(calendar):
    """Mandatory test 3 on real engine output."""
    a = random_candles(calendar, date(2026, 3, 2), date(2026, 6, 30), seed=31)
    cfg = BacktestConfig(risk={"trailing": {"methods": ["atr", "ema", "supertrend", "swing",
                                                        "chandelier", "breakeven"]}},
                         per_source_breakdown=False, strategies=["STR-01", "STR-02", "STR-05",
                                                                  "STR-07", "STR-14"])
    r = BacktestEngine(cfg).run(a)
    moves = [e for e in r.main.events if e["event_type"] == "SL_UPDATED"]
    trades = {t["trade_ref"]: t for t in r.main.trades}
    assert moves
    for e in moves:
        d = trades[e["trade_ref"]]["direction"]
        assert d * (e["payload"]["new"] - e["payload"]["previous"]) > 0


def test_backtest_has_no_lookahead_and_is_reproducible(calendar):
    """Mandatory test 1 at engine level, plus reproducibility."""
    a = random_candles(calendar, date(2026, 3, 2), date(2026, 7, 31), seed=41)
    b = random_candles(calendar, date(2026, 3, 2), date(2026, 7, 31), seed=42, price=48000,
                       instrument="BANKNIFTY")
    cfg = BacktestConfig(per_source_breakdown=False)
    full = BacktestEngine(cfg).run(a, b)
    again = BacktestEngine(cfg).run(a, b)
    assert full.result_hash == again.result_hash and full.main.trades
    k = 1700
    poisoned = a.copy()
    poisoned.iloc[k:, :4] = poisoned.iloc[k:, :4] * 1.3
    cut = BacktestEngine(cfg).run(poisoned, b)
    done = lambda r: [(t["trade_ref"], t["entry_bar"], t["exit_bar"], round(t["net_pnl"], 6))
                      for t in r.main.trades if t["exit_bar"] < k]
    assert done(cut) == done(full)
    other = BacktestConfig(per_source_breakdown=False, strategy_params={"STR-01": {"fast": 5}})
    assert other.config_hash() != cfg.config_hash()


def test_metrics_by_hand():
    t0 = pd.Timestamp("2026-03-09T04:00Z")
    def tr(pnl, hours=2):
        return {"net_pnl": pnl, "costs": 1.0, "r_multiple": pnl / 100, "direction": 1,
                "entry_time": t0, "exit_time": t0 + pd.Timedelta(hours=hours)}
    trades = [tr(200), tr(-100), tr(-100), tr(300), tr(-50)]
    eq = pd.Series([1000, 1200, 1100, 1000, 1300, 1250],
                   index=pd.date_range("2026-03-09", periods=6, freq="D", tz="UTC"))
    m = compute_metrics(trades, eq, 1000)
    assert (m["total_trades"], m["winning_trades"], m["losing_trades"]) == (5, 2, 3)
    assert m["win_rate"] == 0.4 and m["net_pnl"] == 250
    assert m["profit_factor"] == pytest.approx(500 / 250) and m["expectancy"] == 50
    assert m["average_win"] == 250 and m["average_loss"] == pytest.approx(-250 / 3, abs=1e-5)
    assert m["max_drawdown"] == -200 and m["max_drawdown_pct"] == pytest.approx(-200 / 1200)
    assert m["consecutive_losses"] == 2 and m["consecutive_wins"] == 1
    assert m["average_r_multiple"] == pytest.approx(0.5) and m["average_holding_hours"] == 2
    assert m["sharpe_ratio"] is not None and m["sortino_ratio"] is not None
    assert m["monthly"] == [{"period": "2026-03", "net_pnl": 250.0, "return_pct": 0.25}]
    empty = compute_metrics([], eq.iloc[:1], 1000)
    assert empty["total_trades"] == 0 and empty["win_rate"] is None


def test_config_validation():
    with pytest.raises(ValueError):
        BacktestConfig(strategies=["STR-99"])
    with pytest.raises(ValueError):
        BacktestConfig(strategy_params={"STR-01": {"fast": 50}})
    with pytest.raises(ValueError):
        BacktestConfig(signal_source="nope")
    with pytest.raises(ValueError):
        BacktestConfig(start=date(2026, 5, 1), end=date(2026, 4, 1))


def test_engine_uses_lower_timeframe_to_order_intrabar_touches(calendar):
    """Engine-level: 15m bars resolved by 5m bars when both stop and target are touched."""
    from app.data.resampler import resample
    five = random_candles(calendar, date(2026, 3, 9), date(2026, 5, 29), tf="5m", seed=61,
                          vol=0.003)
    fifteen, _ = resample(five, "5m", "15m", calendar)
    cfg = BacktestConfig(strategies=["STR-05", "STR-07"], per_source_breakdown=False,
                         signal_source="STR-07", intrabar_timeframe="5m",
                         risk={"stop": {"method": "atr", "atr_multiple": 0.6},
                               "targets": {"rr": [0.8], "exit_fractions": [1]},
                               "trailing": {"methods": []}})
    plain = BacktestEngine(cfg).run(fifteen)
    resolved = BacktestEngine(cfg).run(fifteen, lower_timeframe=five)
    reasons = lambda r: [t["exit_reason"] for t in r.main.trades]
    ambiguous = reasons(plain).count("stop_ambiguous_bar")
    assert ambiguous > 0
    assert reasons(resolved).count("stop_ambiguous_bar") < ambiguous
    assert "stop_intrabar_resolved" in reasons(resolved)
    assert any(r.startswith("target") for r in reasons(resolved))


def test_targets_after_the_stop_inside_a_bar_are_not_credited(calendar):
    """Review finding: T1, then stop, then T2 within one bar must not credit T2."""
    risk = RiskConfig(stop={"method": "strategy", "buffer_atr": 0},
                      targets={"rr": [1, 2], "exit_fractions": [0.5, 0.5]},
                      trailing={"methods": []})
    rows = list(TREND[:22]) + [(121.5, 130, 116, 121)]
    df = frame(calendar, rows)
    t = df.index[22]
    sub = pd.DataFrame({"open": [121.5, 126, 117], "high": [126, 126, 130],
                        "low": [121, 116, 116.5], "close": [126, 117, 121]},
                       index=pd.DatetimeIndex([t, t + pd.Timedelta("1h"), t + pd.Timedelta("2h")]))
    sim = simulate(calendar, df, {20: 1}, stops={20: 117}, risk=risk, sub={22: sub})
    (tr,) = sim.trades
    assert [leg["reason"] for leg in tr["legs"]] == ["target_1", "stop_intrabar_resolved"]
    assert tr["net_pnl"] == pytest.approx(0)


def test_partial_exits_are_whole_lots(calendar):
    risk = RiskConfig(stop={"method": "strategy", "buffer_atr": 0},
                      targets={"rr": [1, 2], "exit_fractions": [0.5, 0.5]},
                      trailing={"methods": []}, sizing={"lot_size": 65})
    rows = list(TREND[:21]) + [(121, 124, 120.5, 123.5)] + [(123.5, 123.8, 117, 118)]
    sim = simulate(calendar, frame(calendar, rows), {20: 1}, stops={20: 118}, risk=risk)
    assert all(leg["quantity"] % 65 == 0 for leg in sim.trades[0]["legs"])


def test_closing_auction_bars_never_trade(calendar):
    """From 3 Aug 2026 continuous trading ends 15:15; 15:15-15:35 prints are not tradable."""
    from app.data.calendar import SessionSpec  # noqa: F401
    df = random_candles(calendar, date(2026, 9, 1), date(2026, 9, 30), seed=7)
    window = []
    for spec in calendar.sessions_between(date(2026, 9, 1), date(2026, 9, 30)):
        window += spec.optional_grid("15m")
    extra = pd.DataFrame({"open": 20000.0, "high": 20010.0, "low": 19990.0, "close": 20000.0,
                          "volume": 1000.0}, index=pd.DatetimeIndex(window, name="timestamp"))
    full = make_frame(pd.concat([df, extra]).sort_index().reset_index(), "NIFTY", "15m")
    r = BacktestEngine(BacktestConfig(per_source_breakdown=False,
                                      risk={"limits": {"entry_cutoff_minutes": 0}})).run(full)
    from app.core.constants import IST
    for t in r.main.trades:
        assert t["exit_time"].tz_convert(IST).strftime("%H:%M") <= "15:00"
        assert t["entry_time"].tz_convert(IST).strftime("%H:%M") < "15:15"
    assert any("closing-auction" in w for w in r.warnings)


def test_walk_forward_metrics_count_drawdown_from_starting_capital(calendar):
    from app.backtesting.walk_forward import Period, evaluate
    df = random_candles(calendar, date(2026, 3, 2), date(2026, 6, 30), seed=71)
    cfg = BacktestConfig(strategies=["STR-07"], signal_source="STR-07", patterns=[],
                         candlesticks=[], per_source_breakdown=False)
    m = evaluate(cfg, df, Period(start=date(2026, 4, 1), end=date(2026, 6, 30)), 100,
                 calendar=calendar)
    first_loss = None
    full = BacktestEngine(cfg).run(df[df.index >= "2026-04-01"])
    if full.main.trades and full.main.trades[0]["net_pnl"] < 0:
        first_loss = full.main.trades[0]["net_pnl"]
    assert m["max_drawdown"] <= (first_loss or 0)


def test_bar_by_bar_growing_frame_matches_the_backtest(calendar):
    """Live paper trading sees one more candle each time. Stepping a growing frame must make
    exactly the backtest's decisions (the latest candle is never mistaken for a session end)."""
    df = random_candles(calendar, date(2026, 3, 9), date(2026, 4, 10), seed=73)
    cfg = BacktestConfig(strategies=["STR-07"], signal_source="STR-07", patterns=[],
                         candlesticks=[], per_source_breakdown=False)
    full = BacktestEngine(cfg).run(df)
    an = BacktestEngine(cfg).analyse(df, None)
    from app.backtesting.engine import _arrays
    arrays = _arrays("STR-07", an)
    sim = None
    for i in range(len(df)):
        market = build_market(df.iloc[:i + 1], calendar, cfg.risk, "15m")
        if sim is None:
            sim = Simulation(market, arrays, cfg.risk, cfg.costs, cfg.initial_capital, True,
                             True, "exit")
            sim.growing = True
        sim.m = market
        sim.step(i)
    key = lambda ts: [(t["entry_time"], t["exit_time"], round(t["net_pnl"], 6)) for t in ts]
    assert len(sim.trades) > 5 and key(sim.trades) == key(full.main.trades)[:len(sim.trades)]
    assert all(t["exit_reason"] != "session_close_data_ended_early" for t in sim.trades)
