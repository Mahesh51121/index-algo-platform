"""Create and control paper sessions (shared by the API and the worker)."""
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import select

from app.backtesting.engine import BacktestConfig
from app.config import Settings
from app.core.enums import AppMode, EventType
from app.core.exceptions import ConfigurationError, InsufficientHistoryError
from app.core.logging import log_event
from app.core.mode_manager import ModeManager
from app.database import models as m
from app.database.repository import Repository
from app.database.session import transaction
from app.paper.engine import ACTIVE, PaperEngine, strategy_warmup

RESET_PHRASE = "RESET PAPER"


def _origin(repo: Repository, cfg: BacktestConfig, start: datetime) -> datetime | None:
    """First candle of the engine's frame: enough history before `start` for 14 sessions
    and indicator warm-up (plus margin), or the first stored candle if there is less."""
    df = repo.load_candles(cfg.instrument, cfg.timeframe.value, end=start)
    if df.empty:  # no earlier history: start at the first candle; the readiness gate then
        later = repo.load_candles(cfg.instrument, cfg.timeframe.value, start=start)  # waits
        return later.index[0].to_pydatetime() if len(later) else None
    per_day = max(1, int(pd.Series(df.index.date).value_counts().median()))
    need = max(strategy_warmup(cfg) * 2, 20 * per_day, 600)
    return df.index[max(0, len(df) - need)].to_pydatetime()


def create_session(factory, settings: Settings, cfg: BacktestConfig, *, kind: str, name: str,
                   actor: str, replay_start: datetime | None = None,
                   replay_end: datetime | None = None,
                   source_backtest: str | None = None) -> int:
    if not settings.paper_trading_enabled:
        raise ConfigurationError("PAPER_TRADING_ENABLED=false")
    with transaction(factory) as s:
        repo = Repository(s)
        mode = ModeManager(repo, settings).current()
        if kind == "live" and mode is not AppMode.LIVE:
            raise ConfigurationError("live paper sessions require LIVE mode")
        if kind == "replay" and mode is not AppMode.TEST:
            raise ConfigurationError("historical replay sessions run in TEST mode")
        now = datetime.now(timezone.utc)
        start = replay_start if kind == "replay" else now
        if kind == "replay" and (replay_start is None or replay_end is None
                                 or replay_start >= replay_end):
            raise ConfigurationError("replay needs replay_start < replay_end")
        origin = _origin(repo, cfg, start)
        if origin is None:
            raise InsufficientHistoryError("no stored candles before the session start")
        row = m.PaperSession(
            name=name[:80], kind=kind, mode=mode.value,
            status="QUEUED" if kind == "replay" else "RUNNING",
            instrument=cfg.instrument.value, timeframe=cfg.timeframe.value,
            starting_capital=cfg.initial_capital, config=cfg.model_dump(mode="json"),
            config_hash=cfg.config_hash(), source_backtest=source_backtest,
            replay_start=replay_start, replay_end=replay_end, origin=origin,
            started_at=now, state={})
        s.add(row)
        s.flush()
        repo.audit(actor, EventType.PAPER_SESSION_STARTED.value,
                   {"session": row.id, "kind": kind, "config_hash": row.config_hash,
                    "source_backtest": source_backtest})
        log_event(EventType.PAPER_SESSION_STARTED, instrument=row.instrument,
                  timeframe=row.timeframe, source=actor, ref=str(row.id), kind=kind)
        return row.id


def set_paused(factory, session_id: int, paused: bool, actor: str) -> str:
    with transaction(factory) as s:
        row = s.get(m.PaperSession, session_id, with_for_update=True)
        if row is None:
            raise KeyError(session_id)
        if row.status not in ACTIVE:
            raise ConfigurationError(f"session is {row.status}")
        row.status = "PAUSED" if paused else ("QUEUED" if row.kind == "replay" else "RUNNING")
        event = EventType.PAPER_SESSION_PAUSED if paused else EventType.PAPER_SESSION_STARTED
        Repository(s).audit(actor, event.value, {"session": session_id, "resumed": not paused})
        log_event(event, instrument=row.instrument, timeframe=row.timeframe, source=actor,
                  ref=str(session_id))
        return row.status


def stop_session(factory, calendar, session_id: int, actor: str,
                 status: str = "STOPPED") -> None:
    PaperEngine(factory, session_id, calendar).stop("session_stopped", status)
    with transaction(factory) as s:
        Repository(s).audit(actor, EventType.PAPER_SESSION_STOPPED.value,
                            {"session": session_id, "status": status})


def reset_all(factory, calendar, confirmation: str, actor: str) -> list[int]:
    """Stop every active session and archive it as RESET. Nothing is deleted."""
    if confirmation != RESET_PHRASE:
        raise ConfigurationError(f"confirmation must be exactly '{RESET_PHRASE}'")
    with transaction(factory) as s:
        ids = list(s.scalars(select(m.PaperSession.id).where(m.PaperSession.status.in_(ACTIVE))))
    for sid in ids:
        PaperEngine(factory, sid, calendar).stop("paper_reset", "RESET")
    with transaction(factory) as s:
        Repository(s).audit(actor, "PAPER_RESET", {"sessions": ids})
    return ids


def claim_replay(factory) -> int | None:
    """Next replay session the worker should advance (QUEUED or RUNNING, not paused)."""
    with transaction(factory) as s:
        return s.scalar(select(m.PaperSession.id).where(
            m.PaperSession.kind == "replay", m.PaperSession.status.in_(("QUEUED", "RUNNING")))
            .order_by(m.PaperSession.id).with_for_update(skip_locked=True).limit(1))
