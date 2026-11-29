from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import case, func, select

from app.api.deps import Principal, db, operator, viewer
from app.api.schemas import DetectRequest
from app.core.enums import Instrument, PatternStatus, Timeframe
from app.core.exceptions import InsufficientHistoryError
from app.database import models as m
from app.database.repository import AnalysisRepository, Repository
from app.patterns.candlesticks import BULLISH, NAMES
from app.patterns.registry import build_detectors
from app.services import run_analysis

router = APIRouter(prefix="/patterns", tags=["patterns"])


def row_dict(r: m.PatternDetection) -> dict:
    return {"id": r.id, "pattern_id": r.pattern_code, "pattern_name": r.pattern_name,
            "key": r.pattern_key, "timeframe": r.timeframe, "status": r.status,
            "direction": r.direction, "start_time": r.start_time,
            "detection_time": r.detection_time, "completion_time": r.completion_time,
            "breakout_time": r.breakout_time, "boundary_high": r.boundary_high,
            "boundary_low": r.boundary_low, "neckline": r.neckline,
            "invalidation_price": r.invalidation_price, "quality_score": r.quality_score,
            "evidence": r.evidence, "lifecycle": r.lifecycle, "lines": r.lines}


@router.get("")
def catalogue(_: Principal = Depends(viewer)):
    return {"chart_patterns": [{"id": d.id, "name": d.name, "group": d.group}
                               for d in build_detectors().values()],
            "candlesticks": [{"name": n, "direction": "LONG" if n in BULLISH else "SHORT"}
                             for n in NAMES],
            "lifecycle": [s.value for s in PatternStatus]}


@router.post("/detect")
def detect(body: DetectRequest, request: Request, session=Depends(db),
           _: Principal = Depends(operator)):
    try:
        return run_analysis(AnalysisRepository(session), body.instrument, body.timeframe,
                            start=body.start, end=body.end, persist_last=body.persist_last,
                            calendar=request.app.state.calendar)
    except InsufficientHistoryError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/detected")
def detected(instrument: Instrument, timeframe: Timeframe | None = None,
             pattern_id: str | None = None, status: PatternStatus | None = None,
             start: datetime | None = None, end: datetime | None = None,
             limit: int = Query(200, le=5000), session=Depends(db),
             _: Principal = Depends(viewer)):
    q = select(m.PatternDetection).where(
        m.PatternDetection.instrument_id == Repository(session).instrument_id(instrument))
    if timeframe:
        q = q.where(m.PatternDetection.timeframe == timeframe.value)
    if pattern_id:
        q = q.where(m.PatternDetection.pattern_code == pattern_id)
    if status:
        q = q.where(m.PatternDetection.status == status.value)
    if start:
        q = q.where(m.PatternDetection.detection_time >= start)
    if end:
        q = q.where(m.PatternDetection.detection_time <= end)
    rows = session.scalars(q.order_by(m.PatternDetection.detection_time.desc()).limit(limit))
    return [row_dict(r) for r in rows]


@router.get("/candlesticks")
def candlesticks(instrument: Instrument, timeframe: Timeframe, start: datetime | None = None,
                 limit: int = Query(500, le=5000), session=Depends(db),
                 _: Principal = Depends(viewer)):
    q = select(m.CandlestickDetection).where(
        m.CandlestickDetection.instrument_id == Repository(session).instrument_id(instrument),
        m.CandlestickDetection.timeframe == timeframe.value)
    if start:
        q = q.where(m.CandlestickDetection.candle_time >= start)
    rows = session.scalars(q.order_by(m.CandlestickDetection.candle_time.desc()).limit(limit))
    return [{"name": r.name, "direction": r.direction, "candle_time": r.candle_time,
             "evidence": r.evidence} for r in rows]


@router.get("/statistics")
def statistics(instrument: Instrument | None = None, session=Depends(db),
               _: Principal = Depends(viewer)):
    p = m.PatternDetection
    q = select(p.pattern_code, p.pattern_name, func.count(),
               func.sum(case((p.breakout_time.isnot(None), 1), else_=0)),
               func.sum(case((p.status == "INVALIDATED", 1), else_=0)),
               func.avg(p.quality_score)).group_by(p.pattern_code, p.pattern_name)
    if instrument:
        q = q.where(p.instrument_id == Repository(session).instrument_id(instrument))
    out = []
    for code, name, n, broke, invalid, quality in session.execute(q.order_by(p.pattern_code)):
        out.append({"pattern_id": code, "pattern_name": name, "detected": n,
                    "breakouts": int(broke or 0), "invalidated": int(invalid or 0),
                    "breakout_rate": round((broke or 0) / n, 4) if n else None,
                    "average_quality": round(float(quality), 1) if quality else None})
    return out


@router.get("/{detection_id}")
def get_detection(detection_id: int, session=Depends(db), _: Principal = Depends(viewer)):
    row = session.get(m.PatternDetection, detection_id)
    if row is None:
        raise HTTPException(404, "pattern detection not found")
    return row_dict(row)
