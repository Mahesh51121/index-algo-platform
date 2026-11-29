from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select

from app.api.deps import Principal, db, operator, viewer
from app.api.schemas import DetectRequest
from app.core.constants import QUALITY_SCORE_DISCLAIMER
from app.core.enums import Direction, Instrument, Timeframe
from app.core.exceptions import InsufficientHistoryError
from app.database import models as m
from app.database.repository import AnalysisRepository, Repository
from app.core.mode_manager import ModeManager
from app.services import run_analysis

router = APIRouter(prefix="/signals", tags=["signals"])


def row_dict(r: m.SignalRow, symbol: str | None = None) -> dict:
    return {"id": r.id, "instrument": symbol, "timeframe": r.timeframe, "source": r.source_id,
            "time": r.signal_time, "action": r.action, "direction": r.direction,
            "decision": r.decision, "reference_price": r.reference_price,
            "initial_sl": r.initial_sl, "targets": r.targets, "quality_score": r.quality_score,
            "quality_note": QUALITY_SCORE_DISCLAIMER, "reasons": r.reasons,
            "conflicts": r.conflicts}


def _query(session, instrument, timeframe, source, direction, start, end):
    q = select(m.SignalRow, m.InstrumentRow.symbol).join(
        m.InstrumentRow, m.InstrumentRow.id == m.SignalRow.instrument_id)
    if instrument:
        q = q.where(m.InstrumentRow.symbol == instrument.value)
    if timeframe:
        q = q.where(m.SignalRow.timeframe == timeframe.value)
    if source:
        q = q.where(m.SignalRow.source_id == source)
    if direction:
        q = q.where(m.SignalRow.direction == direction.value)
    if start:
        q = q.where(m.SignalRow.signal_time >= start)
    if end:
        q = q.where(m.SignalRow.signal_time <= end)
    return q


@router.get("")
def list_signals(instrument: Instrument | None = None, timeframe: Timeframe | None = None,
                 source: str | None = None, direction: Direction | None = None,
                 start: datetime | None = None, end: datetime | None = None,
                 actionable_only: bool = False, limit: int = Query(200, le=5000),
                 session=Depends(db), _: Principal = Depends(viewer)):
    q = _query(session, instrument, timeframe, source, direction, start, end)
    if actionable_only:
        q = q.where(m.SignalRow.action != "HOLD")
    rows = session.execute(q.order_by(m.SignalRow.signal_time.desc(), m.SignalRow.id.desc())
                           .limit(limit)).all()
    return [row_dict(r, sym) for r, sym in rows]


@router.get("/latest")
def latest(session=Depends(db), _: Principal = Depends(viewer)):
    out = []
    for inst in Instrument:
        for tf in Timeframe:
            row = session.execute(_query(session, inst, tf, "AGGREGATE", None, None, None)
                                  .order_by(m.SignalRow.signal_time.desc()).limit(1)).first()
            if row:
                out.append(row_dict(*row))
    return out


@router.get("/conflicts")
def conflicts(instrument: Instrument | None = None, limit: int = Query(200, le=5000),
              session=Depends(db), _: Principal = Depends(viewer)):
    q = _query(session, instrument, None, "AGGREGATE", None, None, None).where(
        m.SignalRow.decision.like("CONFLICT%"))
    rows = session.execute(q.order_by(m.SignalRow.signal_time.desc()).limit(limit)).all()
    return [row_dict(r, sym) for r, sym in rows]


@router.post("/generate")
def generate(body: DetectRequest, request: Request, session=Depends(db),
             _: Principal = Depends(operator)):
    if ModeManager(Repository(session), request.app.state.settings).paused():
        raise HTTPException(409, "system is paused: no new signals are generated")
    try:
        return run_analysis(AnalysisRepository(session), body.instrument, body.timeframe,
                            start=body.start, end=body.end, persist_last=body.persist_last,
                            calendar=request.app.state.calendar)
    except InsufficientHistoryError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/{signal_id}")
def get_signal(signal_id: int, session=Depends(db), _: Principal = Depends(viewer)):
    row = session.get(m.SignalRow, signal_id)
    if row is None:
        raise HTTPException(404, "signal not found")
    symbol = session.get(m.InstrumentRow, row.instrument_id).symbol
    evidence = session.scalars(select(m.SignalEvidence).where(
        m.SignalEvidence.signal_id == signal_id)).all()
    return {**row_dict(row, symbol),
            "evidence": [{"kind": e.kind, "ref": e.ref, "direction": e.direction,
                          "details": e.details} for e in evidence]}
