"""Paper trading on a real PostgreSQL schema (synthetic candles)."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.backtesting.engine import BacktestConfig, BacktestEngine, _arrays
from app.backtesting.event_loop import Simulation, build_market
from app.config import Settings
from app.core.constants import IST
from app.core.exceptions import ConfigurationError
from app.core.models import Candle
from app.data.ingestion import ingest
from app.database import models as m
from app.database.repository import Repository
from app.database.session import transaction
from app.paper.engine import PaperEngine
from app.paper.live import LivePipeline
from app.paper.reconciliation import reconcile
from app.paper.service import create_session, reset_all, set_paused, stop_session
from app.services import load_with_benchmark
from app.signals.aggregator import analyse
from app.strategies.registry import registry
from tests.conftest import TEST_DB
from tests.synthetic import random_candles

CFG = BacktestConfig(instrument="NIFTY", timeframe="15m",
                     strategies=["STR-01", "STR-05", "STR-07", "STR-14"], patterns=[],
                     candlesticks=[], per_source_breakdown=False)
TEST_SETTINGS = Settings(_env_file=None, database_url=TEST_DB)
ORB = CFG.model_copy(update={"signal_source": "STR-07"})  # fires most days
START = datetime(2026, 10, 1, tzinfo=IST)
END = datetime(2026, 11, 27, 23, 0, tzinfo=IST)


@pytest.fixture()
def stored(db, calendar):
    now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    with transaction(db) as s:
        repo = Repository(s)
        for inst, seed, price in (("NIFTY", 81, 20000), ("BANKNIFTY", 82, 48000)):
            df = random_candles(calendar, date(2026, 7, 1), date(2026, 11, 27), seed=seed,
                                price=price, instrument=inst)
            ingest(repo, df.reset_index(), inst, "15m", "synthetic", calendar, now=now)
    return db


def replay(db, calendar, cfg=CFG, start=START, end=END, chunk=None, fresh=False):
    sid = create_session(db, TEST_SETTINGS, cfg, kind="replay", name="t", actor="t",
                         replay_start=start, replay_end=end)
    engine = PaperEngine(db, sid, calendar)
    while True:
        if fresh:  # a new engine object every chunk = a restart every chunk
            engine = PaperEngine(db, sid, calendar)
        out = engine.process(max_bars=chunk)
        if out["status"] not in ("RUNNING", "QUEUED"):
            return sid


def closed(db, sid):
    with transaction(db) as s:
        rows = s.scalars(select(m.PaperTradeRow).where(m.PaperTradeRow.paper_session_id == sid)
                         .order_by(m.PaperTradeRow.entry_time)).all()
        return [(r.entry_time, r.exit_time, r.direction, r.status, round(r.realized_pnl, 4))
                for r in rows]


def test_replay_reproduces_the_backtest_simulation(stored, calendar):
    sid = replay(stored, calendar)
    with transaction(stored) as s:
        row = s.get(m.PaperSession, sid)
        assert row.status == "COMPLETED"
        df, bench = load_with_benchmark(Repository(s), "NIFTY", "15m", row.origin, END)
    df = BacktestEngine(CFG, calendar)._continuous_only(df, [])
    an = analyse(df, bench, strategies=[registry.create(x) for x in CFG.strategies],
                 candlesticks=[], config=CFG.aggregation, calendar=calendar)
    arrays = _arrays("aggregate", an)
    first = df.index.searchsorted(START)
    arrays.action = arrays.action.copy()
    arrays.action[:first] = 0
    sim = Simulation(build_market(df, calendar, CFG.risk, CFG.timeframe), arrays, CFG.risk,
                     CFG.costs, CFG.initial_capital, True, True, "exit")
    for i in range(first, len(df)):
        sim.step(i)
    for p in list(sim.positions):
        sim._exit(p, len(df) - 1, p.remaining, float(df.close.iloc[-1]), "end", slipped=True)
    expected = [(t["entry_time"].to_pydatetime(), t["exit_time"].to_pydatetime(),
                 "LONG" if t["direction"] > 0 else "SHORT", "CLOSED", round(t["net_pnl"], 4))
                for t in sim.trades]
    got = closed(stored, sid)
    assert len(got) > 5 and got == expected


def test_backtest_with_start_date_matches_replay_over_same_range(stored, calendar):
    """A backtest given start/end warms up on earlier stored candles, so it takes the same
    trades as a paper replay of that range (it used to start cold and miss early trades)."""
    from app.core.enums import AppMode
    from app.services import execute_backtest, submit_backtest
    sid = replay(stored, calendar)
    cfg = CFG.model_copy(update={"start": START.date(), "end": END.date()})
    job = submit_backtest(stored, cfg, AppMode.TEST, "t")
    with transaction(stored) as s:
        run_id = s.scalar(select(m.BacktestRun.id).where(m.BacktestRun.job_id == job))
    execute_backtest(stored, run_id, calendar)
    with transaction(stored) as s:
        run = s.get(m.BacktestRun, run_id)
        assert run.status == "COMPLETED", run.error
        bt = sorted((t.entry_time, t.direction) for t in s.scalars(
            select(m.BacktestTrade).where(m.BacktestTrade.run_id == run_id,
                                          m.BacktestTrade.source_id == "aggregate")))
    got = [(e, d) for e, _, d, _, _ in closed(stored, sid)]
    assert len(got) > 5
    assert [e for e, _ in bt] == [e for e, _ in got]
    assert min(e for e, _ in bt) >= START
    assert any("options view not computed" in w for w in run.warnings)  # no VIX stored


def test_backtest_stores_options_view_when_vix_is_available(stored, calendar):
    from app.core.enums import AppMode
    from app.options.paper import OPTIONS_REFERENCE_KEY
    from app.services import execute_backtest, submit_backtest
    with transaction(stored) as s:
        Repository(s).set_setting(OPTIONS_REFERENCE_KEY, {
            "vix_15m": {"2026-06-01T03:45:00+00:00": 14.0},
            "underlyings": {"NIFTY": {"lot_size": 65, "strike_step": 50}}})
    cfg = CFG.model_copy(update={"start": START.date(), "end": END.date()})
    job = submit_backtest(stored, cfg, AppMode.TEST, "t")
    with transaction(stored) as s:
        run_id = s.scalar(select(m.BacktestRun.id).where(m.BacktestRun.job_id == job))
    execute_backtest(stored, run_id, calendar)
    with transaction(stored) as s:
        n = s.scalar(select(func.count()).select_from(m.BacktestTrade).where(
            m.BacktestTrade.run_id == run_id))
        row = s.scalar(select(m.BacktestMetric).where(m.BacktestMetric.run_id == run_id,
                                                      m.BacktestMetric.scope == "options"))
    assert row is not None and len(row.metrics["trades"]) == n > 0
    assert row.metrics["summary"]["total_trades"] == n
    assert {t["lots"] for t in row.metrics["trades"]} <= {2, 5, 10}
    # trades per day counts every session in the range, not only days with a trade
    with transaction(stored) as s:
        df, _ = load_with_benchmark(Repository(s), "NIFTY", "15m", START, END)
    days = len(set(df.index.tz_convert("Asia/Kolkata").date))
    assert row.metrics["summary"]["trades_per_day"] == round(n / days, 2)


def test_options_view_prices_every_closed_paper_trade(stored, calendar):
    from app.options.paper import OPTIONS_REFERENCE_KEY, session_options_view
    sid = replay(stored, calendar)
    with transaction(stored) as s:
        with pytest.raises(ValueError):
            session_options_view(s, sid, calendar)  # no VIX stored yet
        Repository(s).set_setting(OPTIONS_REFERENCE_KEY, {
            "vix_15m": {"2026-06-01T03:45:00+00:00": 14.0},
            "underlyings": {"NIFTY": {"lot_size": 65, "strike_step": 50}}})
    with transaction(stored) as s:
        out = session_options_view(s, sid, calendar)
    assert out["trades"] and len(out["trades"]) == len(closed(stored, sid))
    t = out["trades"][0]
    assert t["kind"] in ("CE", "PE") and t["strike"] % 50 == 0 and t["lots"] in (2, 5, 10)
    assert t["quantity"] == t["lots"] * 65
    assert out["summary"]["total_trades"] == len(out["trades"])


def test_restart_every_chunk_gives_identical_results(stored, calendar):
    one = replay(stored, calendar)
    many = replay(stored, calendar, chunk=137, fresh=True)
    assert closed(stored, one) == closed(stored, many)
    with transaction(stored) as s:
        a, b = s.get(m.PaperSession, one), s.get(m.PaperSession, many)
        assert a.state["cash"] == pytest.approx(b.state["cash"])
        assert reconcile(s, b)["consistent"]


def test_pause_blocks_new_entries_but_keeps_managing_positions(stored, calendar):
    ref = replay(stored, calendar, cfg=ORB)
    with transaction(stored) as s:  # a trade lasting several bars in an uninterrupted run
        t = next(r for r in s.scalars(select(m.PaperTradeRow).where(
            m.PaperTradeRow.paper_session_id == ref).order_by(m.PaperTradeRow.entry_time))
            if r.exit_time - r.entry_time >= timedelta(minutes=45))
    sid = create_session(stored, TEST_SETTINGS, ORB, kind="replay", name="p", actor="t",
                         replay_start=START, replay_end=END)
    engine = PaperEngine(stored, sid, calendar)
    engine.process(until=t.entry_time)          # stop exactly on the entry candle
    with transaction(stored) as s:
        assert s.scalar(select(func.count()).select_from(m.PaperTradeRow).where(
            m.PaperTradeRow.paper_session_id == sid, m.PaperTradeRow.status == "OPEN")) == 1
        paused_at = s.get(m.PaperSession, sid).last_bar_time
    set_paused(stored, sid, True, "t")
    engine.process(max_bars=400)
    with transaction(stored) as s:
        rows = s.scalars(select(m.PaperTradeRow).where(
            m.PaperTradeRow.paper_session_id == sid)).all()
        assert all(r.entry_time <= paused_at for r in rows)        # nothing new while paused
        assert any(r.status == "CLOSED" for r in rows)              # but the open one was managed
        rejected = s.scalars(select(m.MarketDataEvent).where(
            m.MarketDataEvent.event_type == "SIGNAL_REJECTED")).all()
        assert any(e.payload.get("reason") == "paper session paused" for e in rejected)
    set_paused(stored, sid, False, "t")
    engine.process(max_bars=50)
    stop_session(stored, calendar, sid, "t")
    with transaction(stored) as s:
        row = s.get(m.PaperSession, sid)
        assert row.status == "STOPPED"
        assert not s.scalars(select(m.PaperTradeRow).where(
            m.PaperTradeRow.paper_session_id == sid, m.PaperTradeRow.status == "OPEN")).all()
        assert reconcile(s, row)["consistent"]
        actions = [a.action for a in s.scalars(select(m.AuditLog))]
        assert {"PAPER_SESSION_STARTED", "PAPER_SESSION_PAUSED", "PAPER_SESSION_STOPPED"} <= \
            set(actions)


def test_short_history_blocks_entries(stored, calendar):
    sid = replay(stored, calendar, cfg=ORB, start=datetime(2026, 7, 1, tzinfo=IST),
                 end=datetime(2026, 7, 31, 23, tzinfo=IST))
    with transaction(stored) as s:
        rows = s.scalars(select(m.PaperTradeRow).where(
            m.PaperTradeRow.paper_session_id == sid)).all()
        first_allowed = datetime(2026, 7, 21, tzinfo=IST)  # 14 sessions after 1 July
        assert all(r.entry_time >= first_allowed for r in rows)
        reasons = [e.payload.get("reason", "") for e in s.scalars(select(m.MarketDataEvent))]
        assert any(r.startswith("insufficient history") for r in reasons)


def test_reset_needs_confirmation_and_keeps_history(stored, calendar):
    sid = create_session(stored, TEST_SETTINGS, CFG, kind="replay", name="r", actor="t",
                         replay_start=START, replay_end=END)
    PaperEngine(stored, sid, calendar).process(max_bars=800)
    with pytest.raises(ConfigurationError):
        reset_all(stored, calendar, "yes", "t")
    assert reset_all(stored, calendar, "RESET PAPER", "t") == [sid]
    with transaction(stored) as s:
        assert s.get(m.PaperSession, sid).status == "RESET"
        assert s.scalar(select(func.count()).select_from(m.PaperTradeRow)) > 0
        assert s.scalar(select(func.count()).select_from(m.AuditLog)) >= 2


class FakeTicker:
    MODE_FULL = "full"

    def connect(self, threaded):
        self.on_connect(self, {})

    def close(self):
        pass

    def subscribe(self, tokens):
        pass

    def set_mode(self, mode, tokens):
        pass


def test_live_pipeline_no_duplicate_entries_after_reconnect(db, calendar):
    """Mandatory test 7: replayed ticks, repeated candles and re-sent entries never create a
    second paper position."""
    from app.core.mode_manager import ModeManager
    from app.data.providers.instrument_registry import InstrumentRegistry
    now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    full = random_candles(calendar, date(2026, 7, 1), date(2026, 11, 27), seed=91)
    hist, live = full[full.index < "2026-11-20"], full[full.index >= "2026-11-20"]
    live_settings = Settings(_env_file=None, database_url=TEST_DB, kite_data_provider_enabled=True,
                             kite_api_key="k", app_mode="LIVE", live_market_data_enabled=True)
    with transaction(db) as s:
        ingest(Repository(s), hist.reset_index(), "NIFTY", "15m", "kite", calendar, now=now)
        ModeManager(Repository(s), live_settings).switch("LIVE", "SWITCH TO LIVE", "t")
    sid = create_session(db, live_settings, ORB, kind="live", name="l", actor="t")
    with transaction(db) as s:
        s.get(m.PaperSession, sid).started_at = datetime(2026, 11, 20, tzinfo=IST)
    reg = InstrumentRegistry()
    reg.load_kite_dump([{"tradingsymbol": "NIFTY 50", "segment": "INDICES", "exchange": "NSE",
                         "instrument_token": 1},
                        {"tradingsymbol": "NIFTY BANK", "segment": "INDICES", "exchange": "NSE",
                         "instrument_token": 2}])
    pipe = LivePipeline(db, calendar, reg, FakeTicker, timeframes=("15m",), clock=lambda: now)

    def candle(ts, r):
        return Candle(instrument="NIFTY", timeframe="15m", timestamp=ts.to_pydatetime(),
                      open=r.open, high=r.high, low=r.low, close=r.close, source="kite_stream")

    rows = list(live.iterrows())
    for ts, r in rows:
        pipe.handle(candle(ts, r))

    def counts():
        with transaction(db) as s:
            return (s.scalar(select(func.count()).select_from(m.PaperTradeRow)),
                    s.scalar(select(func.count()).select_from(m.TradeEvent)),
                    s.get(m.PaperSession, sid).state["cash"])
    before = counts()
    assert before[0] > 0, "the live session should have traded"
    for ts, r in rows[-30:]:          # the feed reconnects and re-sends the last candles
        assert pipe.handle(candle(ts, r)) == 1
    assert counts() == before
    partial = candle(*rows[-1]).model_copy(update={"is_complete": False})
    assert pipe.handle(partial) == 0
    with transaction(db) as s:         # even a re-sent entry event is refused by the database
        from app.paper.virtual_orders import VirtualOrderBook
        row = s.get(m.PaperSession, sid)
        trade = s.scalars(select(m.PaperTradeRow)).first()
        VirtualOrderBook(s, row, "aggregate").apply(
            {"event_type": "SIMULATED_ENTRY", "trade_ref": "T99999", "sequence": 1,
             "time": trade.entry_time.isoformat(),
             "payload": {"key": trade.entry_key, "direction": 1, "quantity": 1, "price": 1.0,
                         "initial_sl": 0.5, "targets": [], "costs": 0.0}}, {})
    assert counts() == before
    with transaction(db) as s:
        assert reconcile(s, s.get(m.PaperSession, sid))["consistent"]


def test_failed_batch_leaves_no_stale_state(stored, calendar, monkeypatch):
    """Review finding: a batch that fails after stepping must not leave the engine ahead of
    the database. The retry must produce the same result as an undisturbed run."""
    ref = replay(stored, calendar, cfg=ORB)
    sid = create_session(stored, TEST_SETTINGS, ORB, kind="replay", name="f", actor="t",
                         replay_start=START, replay_end=END)
    engine = PaperEngine(stored, sid, calendar)
    engine.process(max_bars=120)
    import app.paper.engine as pe
    real = pe.VirtualOrderBook.mark_open
    monkeypatch.setattr(pe.VirtualOrderBook, "mark_open",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        engine.process(max_bars=300)            # steps bars, then the transaction rolls back
    monkeypatch.setattr(pe.VirtualOrderBook, "mark_open", real)
    while engine.process(max_bars=300)["status"] == "RUNNING":
        pass
    assert closed(stored, sid) == closed(stored, ref)
    with transaction(stored) as s:
        assert reconcile(s, s.get(m.PaperSession, sid))["consistent"]


def test_chunk_boundary_on_a_session_that_ended_early(stored, calendar):
    """Review finding: a replay chunk ending on the last bar of a short session must still
    square off that session, exactly as a single pass does."""
    with transaction(stored) as s:   # remove the last 4 candles of every October session
        iid = Repository(s).instrument_id("NIFTY")
        for d in calendar.sessions_between(date(2026, 10, 1), date(2026, 10, 31)):
            for t in d.required_grid("15m")[-4:]:
                s.query(m.HistoricalCandle).filter_by(instrument_id=iid, timeframe="15m",
                                                      timestamp=t).delete()
    one = replay(stored, calendar, cfg=ORB)
    sid = create_session(stored, TEST_SETTINGS, ORB, kind="replay", name="c", actor="t",
                         replay_start=START, replay_end=END)
    for d in calendar.sessions_between(date(2026, 10, 1), date(2026, 10, 31)):
        PaperEngine(stored, sid, calendar).process(until=d.required_grid("15m")[-5])
    while PaperEngine(stored, sid, calendar).process(max_bars=500)["status"] == "RUNNING":
        pass
    assert closed(stored, sid) == closed(stored, one)
    with transaction(stored) as s:
        reasons = {e.payload.get("reason") for e in s.scalars(select(m.TradeEvent))}
        assert "missed_session_close" not in reasons
