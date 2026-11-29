from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text

from app.api.deps import Principal, db, operator, viewer
from app.api.schemas import Confirm, ModeChange
from app.core.exceptions import ConfigurationError
from app.core.mode_manager import ModeManager, confirmation_phrase
from app.database import models as m
from app.database.repository import Repository

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/health")
def health(request: Request, session=Depends(db)):
    """Unauthenticated liveness probe; reveals no configuration."""
    session.execute(text("select 1"))
    return {"status": "ok", "time": datetime.now(timezone.utc).isoformat()}


@router.get("/whoami")
def whoami(who: Principal = Depends(viewer)):
    """The role of the presented token (viewer or operator)."""
    return {"role": who.role}


@router.get("/mode")
def get_mode(request: Request, session=Depends(db), _: Principal = Depends(viewer)):
    mm = ModeManager(Repository(session), request.app.state.settings)
    current = mm.current()
    return {"mode": current.value, "paused": mm.paused(),
            "real_money_execution": False,
            "switch_confirmations": {t: confirmation_phrase(t) for t in ("TEST", "LIVE")}}


@router.post("/mode")
def set_mode(body: ModeChange, request: Request, session=Depends(db),
             who: Principal = Depends(operator)):
    mm = ModeManager(Repository(session), request.app.state.settings)
    try:
        mode = mm.switch(body.mode, body.confirmation, who.actor)
    except ConfigurationError as exc:
        session.commit()  # keep the audited refusal
        raise HTTPException(409, str(exc)) from None
    return {"mode": mode.value}


@router.post("/pause")
def pause(request: Request, session=Depends(db), who: Principal = Depends(operator)):
    ModeManager(Repository(session), request.app.state.settings).set_paused(True, who.actor)
    return {"paused": True}


@router.post("/resume")
def resume(body: Confirm, request: Request, session=Depends(db),
           who: Principal = Depends(operator)):
    if body.confirmation != "RESUME":
        raise HTTPException(400, "confirmation must be 'RESUME'")
    ModeManager(Repository(session), request.app.state.settings).set_paused(False, who.actor)
    return {"paused": False}


@router.get("/configuration")
def configuration(request: Request, _: Principal = Depends(viewer)):
    return request.app.state.settings.public_dict()


@router.get("/status")
def detailed_status(request: Request, session=Depends(db), _: Principal = Depends(viewer)):
    counts = {name: session.scalar(select(func.count()).select_from(model)) for name, model in
              (("candles", m.HistoricalCandle), ("patterns", m.PatternDetection),
               ("signals", m.SignalRow), ("backtests", m.BacktestRun))}
    queued = session.scalar(select(func.count()).select_from(m.BacktestRun)
                            .where(m.BacktestRun.status.in_(["QUEUED", "RUNNING"])))
    return {"database": "ok", "counts": counts, "backtests_in_queue": queued,
            "kite": request.app.state.kite.status()}


@router.get("/audit")
def audit(limit: int = 100, session=Depends(db), _: Principal = Depends(viewer)):
    rows = session.scalars(select(m.AuditLog).order_by(m.AuditLog.id.desc())
                           .limit(min(limit, 1000))).all()
    return [{"id": r.id, "time": r.created_at, "actor": r.actor, "action": r.action,
             "details": r.details} for r in rows]
