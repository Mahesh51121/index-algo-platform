"""WebSocket streams. Every message uses one envelope with a monotonic sequence number taken
from the database, so a reconnecting client resumes with ?after=<sequence> and can detect
missing or out-of-order updates."""
import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.api.deps import role_for_token
from app.database import models as m
from app.database.session import transaction

router = APIRouter()
POLL_SECONDS = 1.0
AUTH_TIMEOUT = 5.0


def envelope(event_type: str, sequence: int, payload: dict, instrument=None, timeframe=None,
             timestamp=None) -> dict:
    return {"event_id": str(uuid.uuid4()), "event_type": event_type, "instrument": instrument,
            "timeframe": timeframe,
            "timestamp": (timestamp or datetime.now(timezone.utc)).isoformat(),
            "sequence": sequence, "payload": payload}


async def _authenticate(ws: WebSocket) -> bool:
    """First message must be {"type": "auth", "token": ...}; tokens never go in the URL."""
    await ws.accept()
    try:
        msg = await asyncio.wait_for(ws.receive_json(), AUTH_TIMEOUT)
    except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
        await ws.close(code=4401)
        return False
    if not (isinstance(msg, dict) and msg.get("type") == "auth"
            and role_for_token(ws.app.state.settings, msg.get("token"))):
        await ws.close(code=4401)
        return False
    await ws.send_json(envelope("AUTHENTICATED", 0, {}))
    return True


async def _stream(ws: WebSocket, fetch, after: int):
    factory = ws.app.state.session_factory
    try:
        while True:
            rows = await asyncio.to_thread(lambda a=after: _in_tx(factory, fetch, a))
            for seq, message in rows:
                await ws.send_json(message)
                after = seq
            await asyncio.sleep(POLL_SECONDS)
    except (WebSocketDisconnect, RuntimeError):
        return


def _in_tx(factory, fetch, after):
    with transaction(factory) as s:
        return fetch(s, after)


def _market(s, after):
    rows = s.execute(select(m.MarketDataEvent, m.InstrumentRow.symbol)
                     .outerjoin(m.InstrumentRow, m.InstrumentRow.id == m.MarketDataEvent.instrument_id)
                     .where(m.MarketDataEvent.id > after).order_by(m.MarketDataEvent.id)
                     .limit(500)).all()
    return [(r.id, envelope(r.event_type, r.id, {"source": r.source, **r.payload}, sym,
                            r.timeframe, r.event_time)) for r, sym in rows]


def _signals(s, after):
    rows = s.execute(select(m.SignalRow, m.InstrumentRow.symbol)
                     .join(m.InstrumentRow, m.InstrumentRow.id == m.SignalRow.instrument_id)
                     .where(m.SignalRow.id > after).order_by(m.SignalRow.id).limit(500)).all()
    return [(r.id, envelope("SIGNAL", r.id, {
        "id": r.id, "source": r.source_id, "action": r.action, "direction": r.direction,
        "decision": r.decision, "reference_price": r.reference_price,
        "quality_score": r.quality_score, "reasons": r.reasons}, sym, r.timeframe,
        r.signal_time)) for r, sym in rows]


def _paper(s, after):
    rows = s.execute(select(m.TradeEvent, m.PaperTradeRow.paper_session_id,
                            m.PaperSession.instrument, m.PaperSession.timeframe)
                     .join(m.PaperTradeRow, m.PaperTradeRow.id == m.TradeEvent.paper_trade_id)
                     .join(m.PaperSession, m.PaperSession.id == m.PaperTradeRow.paper_session_id)
                     .where(m.TradeEvent.id > after).order_by(m.TradeEvent.id).limit(500)).all()
    return [(e.id, envelope(e.event_type, e.id, {"session_id": sid, "trade_ref": e.trade_ref,
                                                 **e.payload}, inst, tf, e.event_time))
            for e, sid, inst, tf in rows]


@router.websocket("/ws/v1/paper")
async def paper_stream(ws: WebSocket, after: int = 0):
    if await _authenticate(ws):
        await _stream(ws, _paper, after)


@router.websocket("/ws/v1/market")
async def market_stream(ws: WebSocket, after: int = 0):
    if await _authenticate(ws):
        await _stream(ws, _market, after)


@router.websocket("/ws/v1/signals")
async def signal_stream(ws: WebSocket, after: int = 0):
    if await _authenticate(ws):
        await _stream(ws, _signals, after)


@router.websocket("/ws/v1/backtests/{job_id}")
async def backtest_stream(ws: WebSocket, job_id: str):
    if not await _authenticate(ws):
        return
    factory, seq, last = ws.app.state.session_factory, 0, None
    try:
        while True:
            def read(s, _):
                r = s.scalar(select(m.BacktestRun).where(m.BacktestRun.job_id == job_id))
                return None if r is None else (r.status, r.progress, r.error)
            state = await asyncio.to_thread(lambda: _in_tx(factory, read, 0))
            if state is None:
                await ws.send_json(envelope("NOT_FOUND", seq + 1, {"job_id": job_id}))
                await ws.close(code=4404)
                return
            if state != last:
                seq += 1
                last = state
                await ws.send_json(envelope("BACKTEST_PROGRESS", seq, {
                    "job_id": job_id, "status": state[0], "progress": state[1],
                    "error": state[2]}))
            if state[0] in ("COMPLETED", "FAILED"):
                await ws.close()
                return
            await asyncio.sleep(POLL_SECONDS)
    except (WebSocketDisconnect, RuntimeError):
        return
