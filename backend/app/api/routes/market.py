from datetime import datetime, timezone

import pandas as pd
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from sqlalchemy import func, select

from app.api.deps import Principal, db, operator, viewer
from app.core.constants import IST
from app.core.enums import EventType, Instrument, Timeframe
from app.core.logging import log_event
from app.core.exceptions import ProviderError
from app.data.ingestion import ingest
from app.data.memory_store import SessionMemory
from app.data.providers.csv_provider import read_csv
from app.data.providers.instrument_registry import INSTRUMENTS
from app.database import models as m
from app.database.repository import Repository
from app.indicators.registry import REQUIRED, IndicatorCache, warmup_bars

router = APIRouter(prefix="/market", tags=["market"])
MAX_UPLOAD = 50 * 1024 * 1024


def candle_rows(df: pd.DataFrame) -> list[dict]:
    return [{"time": t.isoformat(), "time_ist": t.tz_convert(IST).isoformat(),
             "open": r.open, "high": r.high, "low": r.low, "close": r.close,
             "volume": None if pd.isna(r.volume) else r.volume}
            for t, r in zip(df.index, df.itertuples(index=False))]


@router.get("/instruments")
def instruments(_: Principal = Depends(viewer)):
    return [{"symbol": d.symbol.value, "name": d.name, "exchange": d.exchange,
             "volume_note": "index level only: no traded volume"} for d in INSTRUMENTS.values()]


@router.get("/candles")
def candles(instrument: Instrument, timeframe: Timeframe, start: datetime | None = None,
            end: datetime | None = None, limit: int = Query(2000, ge=1, le=20000),
            session=Depends(db), _: Principal = Depends(viewer)):
    repo = Repository(session)
    df = repo.load_candles(instrument, timeframe.value, start, end).iloc[-limit:]
    c = m.HistoricalCandle
    sources = []
    if len(df):
        sources = sorted(session.scalars(select(c.source).distinct().where(
            c.instrument_id == repo.instrument_id(instrument), c.timeframe == timeframe.value,
            c.timestamp >= df.index[0].to_pydatetime(),
            c.timestamp <= df.index[-1].to_pydatetime())))
    return {"instrument": instrument, "timeframe": timeframe, "sources": sources,
            "candles": candle_rows(df)}


@router.post("/import")
async def import_csv(request: Request, file: UploadFile = File(...),
                     instrument: Instrument = Form(...), timeframe: Timeframe = Form(...),
                     source: str = Form("csv_upload"), session=Depends(db),
                     who: Principal = Depends(operator)):
    body = await file.read(MAX_UPLOAD + 1)
    if len(body) > MAX_UPLOAD:
        raise HTTPException(413, "file larger than 50 MB")
    import io
    try:
        raw = read_csv(io.BytesIO(body))
    except (ProviderError, ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(422, f"unreadable CSV: {exc}") from None
    repo = Repository(session)
    out = ingest(repo, raw, instrument, timeframe, source[:40], request.app.state.calendar)
    repo.audit(who.actor, "CSV_IMPORT", {"instrument": instrument.value,
                                         "timeframe": timeframe.value, "file": file.filename,
                                         "accepted": out["accepted"]})
    return out


@router.get("/status")
def status(request: Request, session=Depends(db), _: Principal = Depends(viewer)):
    repo, now = Repository(session), datetime.now(timezone.utc)
    cal = request.app.state.calendar
    out = []
    for inst in Instrument:
        for tf in Timeframe:
            c = m.HistoricalCandle
            last, n = session.execute(select(func.max(c.timestamp), func.count()).where(
                c.instrument_id == repo.instrument_id(inst), c.timeframe == tf.value)).one()
            sessions = session.scalar(select(func.count()).select_from(m.TradingSession).where(
                m.TradingSession.instrument_id == repo.instrument_id(inst),
                m.TradingSession.timeframe == tf.value, m.TradingSession.is_complete))
            ready = SessionMemory(repo, cal, request.app.state.settings.minimum_trading_sessions
                                  ).readiness(inst, tf, now)
            out.append({"instrument": inst.value, "timeframe": tf.value, "candles": n,
                        "last_candle": last, "complete_sessions_stored": sessions,
                        "age_minutes": round((now - last).total_seconds() / 60, 1) if last else None,
                        "live_ready": ready.ready, "readiness": ready.to_dict()})
    today = cal.session_for(now.astimezone(IST).date()) if cal.is_covered(
        now.astimezone(IST).date()) else None
    return {"market_open": bool(today and today.open <= now < today.window_end),
            "today_session": None if not today else {"open": today.open,
                                                     "close": today.continuous_end,
                                                     "kind": today.kind},
            "series": out}


@router.get("/indicators")
def indicators(instrument: Instrument, timeframe: Timeframe,
               names: list[str] = Query(default=list(REQUIRED)), start: datetime | None = None,
               end: datetime | None = None, limit: int = Query(1000, ge=1, le=20000),
               session=Depends(db), _: Principal = Depends(viewer)):
    unknown = set(names) - set(REQUIRED)
    if unknown:
        raise HTTPException(422, f"unknown indicators {sorted(unknown)}")
    repo = Repository(session)
    df = repo.load_candles(instrument, timeframe.value, end=end)
    if start is not None:  # keep enough earlier bars to warm the indicators up
        first = df.index.searchsorted(pd.Timestamp(start))
        need = max(warmup_bars(n) for n in names)
        df = df.iloc[max(0, first - need):]
    cache = IndicatorCache(df)
    log_event(EventType.INDICATOR_CALCULATED, instrument=instrument.value,
              timeframe=timeframe.value, source="api", names=list(names), bars=len(df))
    keep = df.index[-limit:] if start is None else df.index[df.index >= pd.Timestamp(start)][-limit:]
    out = {}
    for name in names:
        values = cache.get(name).reindex(keep)
        frame = values.to_frame(name) if isinstance(values, pd.Series) else values
        out[name] = {"warmup_bars": warmup_bars(name),
                     "columns": {c: [None if pd.isna(v) else round(float(v), 4)
                                     for v in frame[c]] for c in frame.columns}}
    return {"times": [t.isoformat() for t in keep], "indicators": out,
            "volume_note": "VWAP/volume indicators are null when the source has no volume"}


@router.get("/sessions")
def sessions(instrument: Instrument, timeframe: Timeframe, limit: int = Query(30, le=500),
             session=Depends(db), _: Principal = Depends(viewer)):
    repo = Repository(session)
    rows = session.scalars(select(m.TradingSession).where(
        m.TradingSession.instrument_id == repo.instrument_id(instrument),
        m.TradingSession.timeframe == timeframe.value)
        .order_by(m.TradingSession.session_date.desc()).limit(limit)).all()
    return [{"date": r.session_date, "kind": r.kind, "expected": r.expected_candles,
             "actual": r.actual_candles, "complete": r.is_complete,
             "missing": r.missing[:50], "summary": r.summary} for r in rows]


@router.get("/data-quality")
def data_quality(instrument: Instrument | None = None, limit: int = Query(200, le=2000),
                 session=Depends(db), _: Principal = Depends(viewer)):
    q = select(m.DataQualityEvent).order_by(m.DataQualityEvent.id.desc()).limit(limit)
    if instrument:
        q = q.where(m.DataQualityEvent.instrument_id == Repository(session).instrument_id(
            instrument))
    return [{"id": r.id, "time": r.event_time, "kind": r.kind, "severity": r.severity,
             "timeframe": r.timeframe, "source": r.source, "details": r.details}
            for r in session.scalars(q)]
