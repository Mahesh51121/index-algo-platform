from datetime import datetime
from typing import Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from app.api.deps import Principal, db, operator, viewer
from app.backtesting.engine import BacktestConfig
from app.backtesting.metrics import compute_metrics
from app.core.exceptions import ConfigurationError, InsufficientHistoryError
from app.database import models as m
from app.paper import service
from app.paper.engine import view
from app.paper.reconciliation import reconcile

router = APIRouter(prefix="/paper", tags=["paper"])
reports = APIRouter(prefix="/reports", tags=["reports"])


class SessionCreate(BaseModel):
    name: str = "paper session"
    kind: Literal["replay", "live"] = "replay"
    config: dict | None = None
    from_backtest: str | None = None
    replay_start: datetime | None = None
    replay_end: datetime | None = None


class Confirm(BaseModel):
    confirmation: str


def session_dict(row: m.PaperSession, session) -> dict:
    return {"id": row.id, "name": row.name, "kind": row.kind, "mode": row.mode,
            "status": row.status, "instrument": row.instrument, "timeframe": row.timeframe,
            "config_hash": row.config_hash, "source_backtest": row.source_backtest,
            "replay_start": row.replay_start, "replay_end": row.replay_end,
            "last_bar_time": row.last_bar_time, "started_at": row.started_at,
            "stopped_at": row.stopped_at, "error": row.error,
            "portfolio": view(session, row)}


def _session(session, session_id: int) -> m.PaperSession:
    row = session.get(m.PaperSession, session_id)
    if row is None:
        raise HTTPException(404, "paper session not found")
    return row


@router.post("/sessions", status_code=201)
def create(body: SessionCreate, request: Request, session=Depends(db),
           who: Principal = Depends(operator)):
    cfg_dict = body.config
    if body.from_backtest:  # load the tested, versioned configuration
        run = session.scalar(select(m.BacktestRun).where(m.BacktestRun.job_id == body.from_backtest))
        if run is None or run.status != "COMPLETED":
            raise HTTPException(409, "source backtest not found or not completed")
        if "validation" in run.config:
            raise HTTPException(409, "a validation run has no single tested configuration; "
                                     "run a backtest with the selected parameters first")
        cfg_dict = run.config
    try:
        cfg = BacktestConfig.model_validate(cfg_dict or {})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from None
    state = request.app.state
    if body.kind == "live" and state.kite.state != "connected":
        raise HTTPException(409, "connect Kite before starting a live paper session")
    session.commit()
    try:
        sid = service.create_session(state.session_factory, state.settings, cfg, kind=body.kind,
                                     name=body.name, actor=who.actor,
                                     replay_start=body.replay_start, replay_end=body.replay_end,
                                     source_backtest=body.from_backtest)
    except (ConfigurationError, InsufficientHistoryError) as exc:
        raise HTTPException(409, str(exc)) from None
    if body.kind == "live":
        state.start_live()
    return {"id": sid}


@router.get("/sessions")
def list_sessions(limit: int = Query(50, le=500), session=Depends(db),
                  _: Principal = Depends(viewer)):
    rows = session.scalars(select(m.PaperSession).order_by(m.PaperSession.id.desc()).limit(limit))
    return [session_dict(r, session) for r in rows]


@router.get("/sessions/{session_id}")
def get_session(session_id: int, session=Depends(db), _: Principal = Depends(viewer)):
    row = _session(session, session_id)
    return {**session_dict(row, session), "config": row.config,
            "reconciliation": reconcile(session, row)}


def _control(request, session_id, action, who):
    state = request.app.state
    try:
        if action == "stop":
            service.stop_session(state.session_factory, state.calendar, session_id, who.actor)
            return {"id": session_id, "status": "STOPPED"}
        return {"id": session_id, "status": service.set_paused(
            state.session_factory, session_id, action == "pause", who.actor)}
    except KeyError:
        raise HTTPException(404, "paper session not found") from None
    except ConfigurationError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/sessions/{session_id}/pause")
def pause(session_id: int, request: Request, who: Principal = Depends(operator)):
    return _control(request, session_id, "pause", who)


@router.post("/sessions/{session_id}/resume")
def resume(session_id: int, request: Request, who: Principal = Depends(operator)):
    return _control(request, session_id, "resume", who)


@router.post("/sessions/{session_id}/stop")
def stop(session_id: int, request: Request, who: Principal = Depends(operator)):
    return _control(request, session_id, "stop", who)


def _trades(session, session_id: int | None, status: str | None, limit: int):
    q = select(m.PaperTradeRow)
    if session_id:
        q = q.where(m.PaperTradeRow.paper_session_id == session_id)
    if status:
        q = q.where(m.PaperTradeRow.status == status)
    rows = session.scalars(q.order_by(m.PaperTradeRow.id.desc()).limit(limit))
    return [{"id": t.id, "session_id": t.paper_session_id, "trade_ref": t.trade_ref,
             "signal_id": t.signal_id,
             "source": t.strategy_code, "direction": t.direction, "status": t.status,
             "quantity": t.quantity, "entry_time": t.entry_time, "entry_price": t.entry_price,
             "initial_sl": t.initial_sl, "current_sl": t.current_sl, "targets": t.targets,
             "exit_time": t.exit_time, "exit_price": t.exit_price,
             "realized_pnl": round(t.realized_pnl, 2), "unrealized_pnl": round(t.unrealized_pnl, 2)}
            for t in rows]


@router.get("/positions")
def positions(session_id: int | None = None, session=Depends(db),
              _: Principal = Depends(viewer)):
    return _trades(session, session_id, "OPEN", 1000)


@router.get("/trades")
def trades(session_id: int | None = None, status: str | None = None,
           limit: int = Query(1000, le=20000), session=Depends(db),
           _: Principal = Depends(viewer)):
    return _trades(session, session_id, status, limit)


@router.get("/trade-log")
def trade_log(kind: Literal["live", "replay"] | None = None,
              status: Literal["OPEN", "CLOSED"] | None = None,
              instrument: str | None = None, start: datetime | None = None,
              end: datetime | None = None, limit: int = Query(2000, le=20000),
              session=Depends(db), _: Principal = Depends(viewer)):
    """Every paper trade across sessions, newest first, with its session, exit reason and
    costs-included P&L, plus totals for the filtered set. All trades here are simulated."""
    q = select(m.PaperTradeRow, m.PaperSession).join(
        m.PaperSession, m.PaperSession.id == m.PaperTradeRow.paper_session_id)
    if kind:
        q = q.where(m.PaperSession.kind == kind)
    if status:
        q = q.where(m.PaperTradeRow.status == status)
    if instrument:
        q = q.where(m.PaperSession.instrument == instrument)
    if start:
        q = q.where(m.PaperTradeRow.entry_time >= start)
    if end:
        q = q.where(m.PaperTradeRow.entry_time <= end)
    rows = session.execute(q.order_by(m.PaperTradeRow.entry_time.desc().nullslast(),
                                      m.PaperTradeRow.id.desc()).limit(limit)).all()
    ids = [t.id for t, _ in rows]
    reasons: dict[int, list[str]] = {}
    if ids:
        for tid, payload in session.execute(
                select(m.TradeEvent.paper_trade_id, m.TradeEvent.payload).where(
                    m.TradeEvent.paper_trade_id.in_(ids),
                    m.TradeEvent.event_type == "SIMULATED_EXIT").order_by(m.TradeEvent.id)):
            reasons.setdefault(tid, []).append(str((payload or {}).get("reason", "")))
    out = []
    for t, ps in rows:
        out.append({
            "id": t.id, "trade_ref": t.trade_ref, "session_id": ps.id, "session_name": ps.name,
            "session_kind": ps.kind, "instrument": ps.instrument, "timeframe": ps.timeframe,
            "source": t.strategy_code, "signal_id": t.signal_id, "direction": t.direction,
            "status": t.status, "quantity": t.quantity, "entry_time": t.entry_time,
            "entry_price": t.entry_price, "initial_sl": t.initial_sl, "current_sl": t.current_sl,
            "targets": t.targets, "exit_time": t.exit_time, "exit_price": t.exit_price,
            "exit_reasons": reasons.get(t.id, []),
            "realized_pnl": round(t.realized_pnl, 2), "unrealized_pnl": round(t.unrealized_pnl, 2),
            "simulated": True})
    closed = [r for r in out if r["status"] == "CLOSED"]
    wins = [r for r in closed if r["realized_pnl"] > 0]
    summary = {"trades": len(out), "open": len(out) - len(closed), "closed": len(closed),
               "wins": len(wins), "losses": len(closed) - len(wins),
               "win_rate": round(len(wins) / len(closed), 4) if closed else None,
               "realized_pnl": round(sum(r["realized_pnl"] for r in out), 2),
               "unrealized_pnl": round(sum(r["unrealized_pnl"] for r in out), 2)}
    return {"summary": summary, "trades": out}


@router.get("/sessions/{session_id}/options")
def options_view(session_id: int, request: Request, session=Depends(db),
                 _: Principal = Depends(viewer)):
    """Closed trades of this session as 1-strike-ITM calls/puts with 2/5/10 lots by signal
    confidence and Zerodha charges. Premiums are modelled from India VIX."""
    from app.options.paper import session_options_view
    _session(session, session_id)
    try:
        return session_options_view(session, session_id, request.app.state.calendar)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/sessions/{session_id}/events")
def events(session_id: int, trade_ref: str | None = None, limit: int = Query(5000, le=50000),
           session=Depends(db), _: Principal = Depends(viewer)):
    _session(session, session_id)
    q = select(m.TradeEvent, m.PaperTradeRow.trade_ref).join(
        m.PaperTradeRow, m.PaperTradeRow.id == m.TradeEvent.paper_trade_id).where(
        m.PaperTradeRow.paper_session_id == session_id)
    if trade_ref:
        q = q.where(m.PaperTradeRow.trade_ref == trade_ref)
    rows = session.execute(q.order_by(m.TradeEvent.id).limit(limit)).all()
    return [{"id": e.id, "type": e.event_type, "trade_ref": ref, "time": e.event_time,
             "payload": e.payload} for e, ref in rows]


@router.get("/portfolio")
def portfolio_view(session_id: int, snapshots: int = Query(500, le=20000), session=Depends(db),
                   _: Principal = Depends(viewer)):
    row = _session(session, session_id)
    snaps = session.scalars(select(m.PortfolioSnapshot).where(
        m.PortfolioSnapshot.paper_session_id == session_id)
        .order_by(m.PortfolioSnapshot.snapshot_time.desc()).limit(snapshots)).all()
    return {"session_id": session_id, "status": row.status, **view(session, row),
            "snapshots": [{"time": x.snapshot_time, "equity": round(x.equity, 2),
                           "balance": round(x.balance, 2), "realized": round(x.realized_pnl, 2),
                           "unrealized": round(x.unrealized_pnl, 2)} for x in reversed(snaps)]}


@router.post("/reset")
def reset(body: Confirm, request: Request, who: Principal = Depends(operator)):
    try:
        ids = service.reset_all(request.app.state.session_factory, request.app.state.calendar,
                                body.confirmation, who.actor)
    except ConfigurationError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"reset_sessions": ids, "history_kept": True}


@router.get("/live/status")
def live_status(request: Request, _: Principal = Depends(viewer)):
    live = request.app.state.live
    return live.status() if live else {"running": False}


@reports.get("/test-vs-paper")
def test_vs_paper(session_id: int, session=Depends(db), _: Principal = Depends(viewer)):
    """Paper results next to the backtest of the same configuration."""
    row = _session(session, session_id)
    closed = session.scalars(select(m.PaperTradeRow).where(
        m.PaperTradeRow.paper_session_id == session_id, m.PaperTradeRow.status == "CLOSED")
        .order_by(m.PaperTradeRow.exit_time)).all()
    trades = [{"net_pnl": t.realized_pnl, "costs": 0.0,
               "r_multiple": t.realized_pnl / (abs(t.entry_price - t.initial_sl) * t.quantity)
               if t.entry_price != t.initial_sl else 0.0,
               "direction": 1 if t.direction == "LONG" else -1,
               "entry_time": pd.Timestamp(t.entry_time), "exit_time": pd.Timestamp(t.exit_time)}
              for t in closed]
    snaps = session.execute(select(m.PortfolioSnapshot.snapshot_time, m.PortfolioSnapshot.equity)
                            .where(m.PortfolioSnapshot.paper_session_id == session_id)
                            .order_by(m.PortfolioSnapshot.snapshot_time)).all()
    equity = pd.Series([e for _, e in snaps], index=pd.DatetimeIndex([t for t, _ in snaps]),
                       dtype=float) if snaps else pd.Series([row.starting_capital],
                                                            index=[pd.Timestamp(row.started_at)])
    paper = compute_metrics(trades, equity, row.starting_capital)
    paper.pop("total_costs", None)  # costs are already inside realised P&L
    source = session.scalar(select(m.BacktestRun).where(
        (m.BacktestRun.job_id == row.source_backtest) if row.source_backtest else
        (m.BacktestRun.config_hash == row.config_hash))
        .where(m.BacktestRun.status == "COMPLETED").order_by(m.BacktestRun.id.desc()).limit(1))
    backtest = None
    if source:
        met = session.scalar(select(m.BacktestMetric.metrics).where(
            m.BacktestMetric.run_id == source.id, m.BacktestMetric.scope == "overall"))
        backtest = {"job_id": source.job_id, "metrics": met}
    return {"session_id": session_id, "kind": row.kind, "config_hash": row.config_hash,
            "paper": paper, "backtest": backtest,
            "note": "Different periods and sample sizes: compare behaviour, not single numbers."}
