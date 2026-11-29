"""Paper-trading engine: runs the backtest simulation one completed candle at a time.

The same `Simulation` (fill rules, stops, targets, trailing, limits) used by backtests runs
here, so a paper session replayed over stored candles makes the same decisions a backtest
would. State is saved after every batch; a restarted engine continues exactly where it was.

Entries are blocked (open positions are still managed) when the session or the system is
paused, or when fewer than 14 complete sessions / too little warm-up history exist.
"""
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import select

from app.backtesting.engine import BacktestConfig, BacktestEngine, _arrays
from app.backtesting.event_loop import (SignalArrays, Simulation, build_market,
                                        restore_simulation, simulation_state)
from app.core.enums import EventType, Timeframe
from app.core.logging import log_event
from app.data.calendar import ExchangeCalendar
from app.data.frames import session_dates
from app.data.session_manager import check_readiness, check_readiness_from_data
from app.database import models as m
from app.database.repository import AnalysisRepository, Repository
from app.database.session import transaction
from app.paper.portfolio import portfolio
from app.paper.virtual_orders import VirtualOrderBook
from app.patterns.base import PatternConfig
from app.patterns.candlesticks import CandleConfig
from app.patterns.registry import PatternEngine, ScanResult
from app.services import load_with_benchmark
from app.signals.aggregator import NONE, analyse
from app.strategies.registry import registry

ACTIVE = ("QUEUED", "RUNNING", "PAUSED")


def strategy_warmup(cfg: BacktestConfig) -> int:
    return max(registry.create(s, cfg.strategy_params.get(s)).warmup_bars()
               for s in cfg.strategies)


class PaperEngine:
    def __init__(self, factory, session_id: int, calendar: ExchangeCalendar):
        self.factory, self.id, self.calendar = factory, session_id, calendar
        with transaction(factory) as s:
            row = s.get(m.PaperSession, session_id)
            self.cfg = BacktestConfig.model_validate(row.config)
            self.kind = row.kind
        self.tf = Timeframe(self.cfg.timeframe)
        self.bt = BacktestEngine(self.cfg, calendar)
        self.strategies = [registry.create(sid, self.cfg.strategy_params.get(sid))
                           for sid in self.cfg.strategies]
        self.pattern_engine = PatternEngine(PatternConfig(**self.cfg.pattern_config),
                                            self.cfg.patterns)
        self.scanner = self.pattern_engine.scanner()
        self.sim: Simulation | None = None
        self.intraday = self.cfg.intraday_square_off if self.cfg.intraday_square_off \
            is not None else self.tf.is_intraday
        self._ready_cache: dict = {}
        self.warmup = strategy_warmup(self.cfg)

    # ---- data ----
    def _frame(self, s, row, until):
        df, bench = load_with_benchmark(Repository(s), row.instrument, row.timeframe,
                                        row.origin, until)
        df = self.bt._continuous_only(df, [])
        if bench is not None:
            bench = bench[bench.index.isin(df.index)]
            bench = bench if len(bench) else None
        return df, bench

    def _ensure_sim(self, row, market, arrays):
        if self.sim is None:
            self.sim = Simulation(market, arrays, self.cfg.risk, self.cfg.costs,
                                  row.starting_capital, self.intraday,
                                  self.cfg.use_strategy_exits, self.cfg.opposite_signal)
            self.sim.growing = True
            if row.state:
                restore_simulation(self.sim, row.state)
        else:
            self.sim.m, self.sim.s = market, arrays

    def _ready(self, df: pd.DataFrame, i: int, day) -> tuple[bool, str]:
        if day in self._ready_cache and self._ready_cache[day][0]:
            return self._ready_cache[day]
        prefix = df.iloc[:i]
        # Only COMPLETED sessions count: today's partial session never does, so the answer
        # is the same whether the engine starts at the open or restarts mid-day.
        prefix = prefix[session_dates(prefix.index) < day]
        if self.kind == "live":
            r = check_readiness(prefix, self.tf, self.calendar, df.index[i].to_pydatetime(),
                                warmup_bars=self.warmup)
        else:
            r = check_readiness_from_data(prefix, self.tf, self.calendar,
                                          warmup_bars=self.warmup)
        out = (r.ready, "insufficient history: " + "; ".join(r.reasons))
        self._ready_cache[day] = out
        return out

    # ---- processing ----
    def process(self, until: datetime | None = None, max_bars: int | None = None) -> dict:
        """Process stored complete candles not yet seen. Safe to call repeatedly: a candle
        is processed at most once (tracked by last_bar_time)."""
        with transaction(self.factory) as s:
            row = s.get(m.PaperSession, self.id, with_for_update=True)
            if row.status not in ("RUNNING", "QUEUED", "PAUSED"):
                return {"processed": 0, "status": row.status}
            if row.status == "QUEUED":
                row.status = "RUNNING"
            # Always rebuild from the saved state under the row lock: nothing in memory can
            # drift from the database (failed batches roll back cleanly; candles recovered
            # into the past are re-indexed by timestamp; competing processes serialise).
            self.sim = None
            self.scanner = self.pattern_engine.scanner()
            self._ready_cache = {}
            limit = until or row.replay_end
            df, bench = self._frame(s, row, limit)
            if df.empty:
                return {"processed": 0, "status": row.status}
            start_at = row.last_bar_time or row.replay_start or row.started_at
            first = df.index.searchsorted(pd.Timestamp(start_at),
                                          side="right" if row.last_bar_time else "left")
            last = len(df) if max_bars is None else min(len(df), first + max_bars)
            processed = 0
            if first < last:
                processed = self._run(s, row, df, bench, first, last)
            whole = until is None or (row.replay_end is not None and until >= row.replay_end)
            if self.kind == "replay" and whole and last >= len(df) and row.status != "PAUSED":
                self._finish(s, row, "end_of_replay", "COMPLETED")
            return {"processed": processed, "status": row.status,
                    "last_bar_time": row.last_bar_time}

    def _run(self, s, row, full, bench, first: int, last: int) -> int:
        """Analysis sees only candles up to `last`; the market frame is the whole stored
        range, so session-end detection does not depend on where a replay chunk stops."""
        df = full.iloc[:last]
        self.scanner.feed(df)
        an = analyse(df, bench.reindex(df.index) if bench is not None else None,
                     strategies=self.strategies, pattern_scan=ScanResult([], self.scanner.events),
                     candle_config=CandleConfig(**self.cfg.candle_config),
                     candlesticks=self.cfg.candlesticks, config=self.cfg.aggregation,
                     calendar=self.calendar)
        market = build_market(full, self.calendar, self.cfg.risk, self.tf)
        self._ensure_sim(row, market, _arrays(self.cfg.signal_source, an))
        buffer: list[dict] = []
        self.sim.listener = buffer.append
        book = VirtualOrderBook(s, row, self.cfg.signal_source)
        repo = AnalysisRepository(s)
        system_paused = bool((repo.get_setting("paused") or {}).get("paused"))
        days = session_dates(df.index)
        live = self.kind == "live"
        for i in range(first, len(df)):
            blocked = None
            if row.status == "PAUSED":
                blocked = "paper session paused"
            elif system_paused:
                blocked = "system paused"
            else:
                ok, why = self._ready(df, i, days[i])
                blocked = None if ok else why
            before = len(self.sim.trades)
            self.sim.step(i, blocked)
            closed = {t["trade_ref"]: t for t in self.sim.trades[before:]}
            for e in buffer:
                book.apply(e, closed)
            buffer.clear()
            self.sim.events.clear()  # persisted already; keep memory flat
            act = int(self.sim.s.action[i])
            key = f"{self.cfg.signal_source}:{df.index[i].isoformat()}:{act}"
            if act and self.cfg.signal_source in an.strategies:
                src = self.cfg.signal_source
                book.signal_ids[key] = repo.save_signal(
                    an.strategies[src].signal_at(an.ctx, an.strategy_out[src], i), "INDIVIDUAL")
            elif an.frame.decision.iloc[i] != NONE and (live or act):
                agg = an.signal_at(i)
                saved = repo.save_signal(agg.signal, agg.decision, agg.votes)
                if act:
                    book.signal_ids[key] = saved
            if live or i == len(df) - 1 or days[i] != days[min(i + 1, len(df) - 1)]:
                self._snapshot(s, row, full, i)
        book.mark_open(self.sim.positions, float(df.close.iloc[-1]))
        row.state = simulation_state(self.sim)
        row.last_bar_time = df.index[-1].to_pydatetime()
        self.sim.trades = self.sim.trades[-5:]  # closed trades live in the database
        return len(df) - first

    def _snapshot(self, s, row, df, i):
        view = portfolio(simulation_state(self.sim), float(df.close.iloc[i]),
                         self.cfg.risk.sizing.max_leverage)
        s.add(m.PortfolioSnapshot(
            paper_session_id=row.id, snapshot_time=df.index[i].to_pydatetime(),
            balance=view.cash, equity=view.equity, realized_pnl=view.realized_pnl,
            unrealized_pnl=view.unrealized_pnl,
            positions=[{"ref": p.ref, "direction": p.direction, "remaining": p.remaining,
                        "entry_price": p.entry_price, "current_sl": p.trail.current}
                       for p in self.sim.positions]))

    def _finish(self, s, row, reason: str, status: str):
        """Close open positions at the last processed close and end the session."""
        if row.state and row.last_bar_time is not None:
            df, _ = self._frame(s, row, row.last_bar_time)
            if len(df):
                none = np.zeros(len(df))
                dummy = SignalArrays(self.cfg.signal_source, none, none.astype(bool),
                                     none.astype(bool), none, none)
                self._ensure_sim(row, build_market(df, self.calendar, self.cfg.risk, self.tf),
                                 dummy)
                buffer: list[dict] = []
                self.sim.listener = buffer.append
                i = len(df) - 1
                for o in list(self.sim.orders):
                    self.sim.orders.remove(o)
                for p in list(self.sim.positions):
                    self.sim._exit(p, i, p.remaining, float(df.close.iloc[i]), reason,
                                   slipped=True)
                book = VirtualOrderBook(s, row, self.cfg.signal_source)
                closed = {t["trade_ref"]: t for t in self.sim.trades}
                for e in buffer:
                    book.apply(e, closed)
                if buffer:
                    self._snapshot(s, row, df, i)
                row.state = simulation_state(self.sim)
        row.status, row.stopped_at = status, datetime.now(timezone.utc)
        log_event(EventType.PAPER_SESSION_STOPPED, instrument=row.instrument,
                  timeframe=row.timeframe, source="paper", ref=str(row.id), status=status,
                  reason=reason)

    def stop(self, reason: str = "session_stopped", status: str = "STOPPED") -> None:
        with transaction(self.factory) as s:
            row = s.get(m.PaperSession, self.id, with_for_update=True)
            if row.status in ACTIVE:
                self._finish(s, row, reason, status)


def view(session, row: m.PaperSession) -> dict:
    last_close = None
    if row.last_bar_time:
        c = m.HistoricalCandle
        last_close = session.scalar(select(c.close).where(
            c.instrument_id == Repository(session).instrument_id(row.instrument),
            c.timeframe == row.timeframe, c.timestamp == row.last_bar_time))
    lev = BacktestConfig.model_validate(row.config).risk.sizing.max_leverage
    state = row.state or {"capital": row.starting_capital, "cash": row.starting_capital}
    return portfolio(state, last_close, lev).to_dict()
