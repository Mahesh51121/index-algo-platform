"""LIVE pipeline: Kite ticks -> candle builders -> stored candles -> live paper sessions.

Runs inside the API process (which holds the Kite session in memory, so the access token
never has to be shared). Tick callbacks only build candles; analysis runs on a separate
thread fed by a queue, so a slow analysis never stalls tick handling.
"""
import queue
import threading
import time
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import select

from app.core.enums import EventType, Instrument, Timeframe
from app.core.logging import log_event
from app.data.candle_builder import CandleBuilder
from app.data.ingestion import ingest
from app.data.providers.market_stream import KiteMarketStream
from app.database import models as m
from app.database.repository import Repository
from app.database.session import transaction
from app.paper.engine import PaperEngine


class LivePipeline:
    def __init__(self, factory, calendar, registry, ticker_factory,
                 timeframes=tuple(Timeframe), clock=lambda: datetime.now(timezone.utc)):
        self.factory, self.calendar, self.registry = factory, calendar, registry
        self.ticker_factory, self.clock = ticker_factory, clock
        self.builders = [CandleBuilder(i, tf, calendar) for i in Instrument for tf in timeframes]
        self.queue: queue.Queue = queue.Queue()
        self.stream: KiteMarketStream | None = None
        self.running = False
        self.stats = {"candles": 0, "partial": 0, "processed_sessions": 0, "errors": 0}
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self.stream = KiteMarketStream(self.ticker_factory(), self.registry, self.builders,
                                       self.queue.put, clock=self.clock)
        self.stream.start()
        for target in (self._consume, self._flush_loop):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self.running = False
        if self.stream:
            self.stream.stop()
        self.queue.put(None)

    def _flush_loop(self) -> None:
        while self.running:
            self.stream.flush()
            time.sleep(1)

    def _consume(self) -> None:
        while self.running:
            candle = self.queue.get()
            if candle is None:
                return
            try:
                self.handle(candle)
            except Exception as exc:  # keep the pipeline alive; the error is logged
                self.stats["errors"] += 1
                log_event(EventType.DATA_GAP_DETECTED, instrument=str(candle.instrument),
                          source="live_pipeline", status="error", error=type(exc).__name__)

    def handle(self, candle) -> int:
        """Store one completed candle and advance matching live sessions."""
        inst, tf = candle.instrument.value, candle.timeframe.value
        if not candle.is_complete:
            self.stats["partial"] += 1
            with transaction(self.factory) as s:
                Repository(s).quality_event(inst, tf, "partial_live_candle", "kite_stream",
                                            {"timestamp": candle.timestamp.isoformat()},
                                            self.clock())
            return 0  # never stored, never traded; history sync recovers the bar later
        raw = pd.DataFrame([{"timestamp": candle.timestamp, "open": candle.open,
                             "high": candle.high, "low": candle.low, "close": candle.close,
                             "volume": candle.volume}])
        with transaction(self.factory) as s:
            ingest(Repository(s), raw, inst, tf, "kite_stream", self.calendar,
                   "none_index" if candle.volume is None else "exchange_traded", self.clock())
            ids = list(s.scalars(select(m.PaperSession.id).where(
                m.PaperSession.kind == "live", m.PaperSession.instrument == inst,
                m.PaperSession.timeframe == tf,
                m.PaperSession.status.in_(("RUNNING", "PAUSED")))))
        self.stats["candles"] += 1
        for sid in ids:  # engines rebuild from saved state each time; a failure cannot leave
            PaperEngine(self.factory, sid, self.calendar).process()  # stale memory behind
            self.stats["processed_sessions"] += 1
        return len(ids)

    def status(self) -> dict:
        return {"running": self.running,
                "stream": None if not self.stream else self.stream.state,
                "freshness": None if not self.stream else self.stream.freshness(),
                "queued_candles": self.queue.qsize(), **self.stats}
