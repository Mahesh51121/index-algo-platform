from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import ValidationError
from sqlalchemy import delete, select

from app.api.deps import Principal, db, operator, viewer
from app.backtesting.engine import BacktestConfig
from app.core.mode_manager import ModeManager
from app.database import models as m
from app.database.repository import Repository
from app.backtesting.walk_forward import ValidationSpec
from app.services import submit_backtest, submit_validation

router = APIRouter(prefix="/backtests", tags=["backtests"])


def _run(session, job_id: str) -> m.BacktestRun:
    row = session.scalar(select(m.BacktestRun).where(m.BacktestRun.job_id == job_id))
    if row is None:
        raise HTTPException(404, "backtest not found")
    return row


def summary(r: m.BacktestRun, metrics: dict | None = None) -> dict:
    return {"job_id": r.job_id, "status": r.status, "progress": r.progress, "mode": r.mode,
            "created_at": r.created_at, "started_at": r.started_at,
            "finished_at": r.finished_at, "error": r.error, "warnings": r.warnings,
            "config_hash": r.config_hash, "data_hash": r.data_hash,
            "result_hash": r.result_hash, "instrument": r.config.get("instrument"),
            "timeframe": r.config.get("timeframe"),
            "signal_source": r.config.get("signal_source"),
            "kind": "validation" if "validation" in r.config else "backtest", "metrics": metrics}


@router.post("", status_code=202)
def create(body: dict, request: Request, session=Depends(db),
           who: Principal = Depends(operator)):
    if not request.app.state.settings.backtest_enabled:
        raise HTTPException(409, "BACKTEST_ENABLED=false")
    try:
        cfg = BacktestConfig.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from None
    mode = ModeManager(Repository(session), request.app.state.settings).current()
    session.commit()
    job = submit_backtest(request.app.state.session_factory, cfg, mode, who.actor)
    return {"job_id": job, "status": "QUEUED", "config_hash": cfg.config_hash()}


@router.post("/validation", status_code=202)
def create_validation(body: dict, request: Request, session=Depends(db),
                      who: Principal = Depends(operator)):
    """Train/validation/test splits or rolling walk-forward over a parameter grid.

    Body: {"base": BacktestConfig, "validation": ValidationSpec}. The result is stored on the
    run under breakdown.validation."""
    if not request.app.state.settings.backtest_enabled:
        raise HTTPException(409, "BACKTEST_ENABLED=false")
    try:
        cfg = BacktestConfig.model_validate(body.get("base") or {})
        spec = ValidationSpec.model_validate(body.get("validation") or {})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from None
    if cfg.signal_source.startswith("STR-") and cfg.signal_source not in spec.grid:
        raise HTTPException(422, f"the signal source is {cfg.signal_source}; the grid must "
                                 "include its parameters")
    if cfg.signal_source in ("patterns", "candlesticks"):
        raise HTTPException(422, "strategy parameters do not affect a pattern-only signal source")
    mode = ModeManager(Repository(session), request.app.state.settings).current()
    session.commit()
    job = submit_validation(request.app.state.session_factory, cfg, spec, mode, who.actor)
    return {"job_id": job, "status": "QUEUED", "kind": "validation"}


@router.get("")
def list_runs(limit: int = Query(50, le=500), session=Depends(db),
              _: Principal = Depends(viewer)):
    runs = session.scalars(select(m.BacktestRun).order_by(m.BacktestRun.id.desc())
                           .limit(limit)).all()
    metrics = {r.run_id: r.metrics for r in session.scalars(select(m.BacktestMetric).where(
        m.BacktestMetric.scope == "overall", m.BacktestMetric.run_id.in_([r.id for r in runs])))}
    return [summary(r, metrics.get(r.id)) for r in runs]


@router.get("/{job_id}")
def get_run(job_id: str, session=Depends(db), _: Principal = Depends(viewer)):
    r = _run(session, job_id)
    rows = session.scalars(select(m.BacktestMetric).where(m.BacktestMetric.run_id == r.id)).all()
    by_scope = {x.scope: x.metrics for x in rows}
    opts = by_scope.get("options")
    return {**summary(r, by_scope.get("overall")), "config": r.config,
            "options_summary": opts.get("summary") if opts else None,
            "breakdown": {k: v for k, v in by_scope.items() if k not in ("overall", "options")}}


@router.get("/{job_id}/options")
def options(job_id: str, session=Depends(db), _: Principal = Depends(viewer)):
    """The backtest's trades as 1-strike-ITM calls/puts: 2/5/10 lots by signal confidence,
    Zerodha charges, premiums modelled from India VIX."""
    r = _run(session, job_id)
    row = session.scalar(select(m.BacktestMetric).where(m.BacktestMetric.run_id == r.id,
                                                        m.BacktestMetric.scope == "options"))
    if row is None:
        raise HTTPException(409, "no options view for this run (it needs India VIX from a "
                                 "Kite login before the backtest ran)")
    return row.metrics


@router.get("/{job_id}/trades")
def trades(job_id: str, limit: int = Query(5000, le=50000), session=Depends(db),
           _: Principal = Depends(viewer)):
    r = _run(session, job_id)
    rows = session.scalars(select(m.BacktestTrade).where(m.BacktestTrade.run_id == r.id)
                           .order_by(m.BacktestTrade.entry_time).limit(limit))
    return [{"trade_ref": t.trade_ref, "source": t.source_id, "direction": t.direction,
             "entry_time": t.entry_time, "exit_time": t.exit_time,
             "entry_price": t.entry_price, "exit_price": t.exit_price,
             "quantity": t.quantity, "initial_sl": t.initial_sl, "net_pnl": t.net_pnl,
             "costs": t.costs, "r_multiple": t.r_multiple, "exit_reason": t.exit_reason,
             **t.detail} for t in rows]


@router.get("/{job_id}/events")
def events(job_id: str, trade_ref: str | None = None, limit: int = Query(10000, le=100000),
           session=Depends(db), _: Principal = Depends(viewer)):
    """Trade replay: the full ordered event history."""
    r = _run(session, job_id)
    q = select(m.TradeEvent).where(m.TradeEvent.backtest_run_id == r.id)
    if trade_ref:
        q = q.where(m.TradeEvent.trade_ref == trade_ref)
    rows = session.scalars(q.order_by(m.TradeEvent.sequence).limit(limit))
    return [{"sequence": e.sequence, "type": e.event_type, "trade_ref": e.trade_ref,
             "time": e.event_time, "payload": e.payload} for e in rows]


@router.get("/{job_id}/equity")
def equity(job_id: str, session=Depends(db), _: Principal = Depends(viewer)):
    r = _run(session, job_id)
    row = session.scalar(select(m.BacktestMetric).where(m.BacktestMetric.run_id == r.id,
                                                        m.BacktestMetric.scope == "overall"))
    if row is None:
        raise HTTPException(409, f"backtest is {r.status}")
    return {"equity": row.equity_curve, "drawdown": row.drawdown_curve}


@router.delete("/{job_id}")
def remove(job_id: str, session=Depends(db), who: Principal = Depends(operator)):
    r = _run(session, job_id)
    if r.status == "RUNNING":
        raise HTTPException(409, "cannot delete a running backtest")
    session.execute(delete(m.BacktestRun).where(m.BacktestRun.id == r.id))
    Repository(session).audit(who.actor, "BACKTEST_DELETED", {"job_id": job_id})
    return {"deleted": job_id}
