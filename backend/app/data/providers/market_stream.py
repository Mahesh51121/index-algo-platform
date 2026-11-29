"""Kite WebSocket adapter over the SDK's KiteTicker (which performs reconnection)."""
from datetime import datetime, timezone
from typing import Callable

from app.core.enums import EventType, Instrument
from app.core.logging import log_event
from app.data.candle_builder import CandleBuilder, Tick
from app.data.providers.instrument_registry import InstrumentRegistry


def _now() -> datetime:
    return datetime.now(timezone.utc)


def to_tick(raw: dict, registry: InstrumentRegistry) -> Tick | None:
    instrument = registry.by_token(raw.get("instrument_token"))
    stamp, price = raw.get("exchange_timestamp"), raw.get("last_price")
    if instrument is None or stamp is None or not price or price <= 0:
        return None
    # The SDK builds naive datetimes in the HOST's local zone; astimezone() reads them that way.
    return Tick(instrument, float(price), stamp.astimezone(timezone.utc),
                raw.get("volume_traded"))


class KiteMarketStream:
    def __init__(self, ticker, registry: InstrumentRegistry, builders: list[CandleBuilder],
                 on_candle: Callable, clock=_now):
        self.ticker, self.registry, self.builders = ticker, registry, builders
        self.on_candle, self.clock = on_candle, clock
        self.state = "disconnected"
        self.last_tick_at: dict[Instrument, datetime] = {}
        self.rejected_ticks = 0
        ticker.on_connect = self._on_connect
        ticker.on_ticks = self._on_ticks
        ticker.on_close = self._on_close
        ticker.on_error = lambda ws, code, reason: log_event(
            EventType.KITE_DISCONNECTED, source="kite_stream", status="error", code=code)
        ticker.on_reconnect = lambda ws, attempts: setattr(self, "state", "reconnecting")
        ticker.on_noreconnect = lambda ws: setattr(self, "state", "failed")

    def start(self) -> None:
        self.state = "connecting"
        self.ticker.connect(threaded=True)

    def stop(self) -> None:
        self.ticker.close()
        self._on_close(None, 1000, "stopped")

    def _on_connect(self, ws, response) -> None:
        tokens = sorted({self.registry.token(b.instrument) for b in self.builders})
        ws.subscribe(tokens)
        ws.set_mode(ws.MODE_FULL, tokens)  # full mode carries the exchange timestamp
        self.state = "connected"
        for b in self.builders:
            b.on_connect(self.clock())
        log_event(EventType.KITE_CONNECTED, source="kite_stream")

    def _on_close(self, ws, code, reason) -> None:
        if self.state == "disconnected":
            return
        self.state = "disconnected"
        for b in self.builders:
            b.on_disconnect(self.clock())
        log_event(EventType.KITE_DISCONNECTED, source="kite_stream", code=code)

    def _on_ticks(self, ws, ticks: list[dict]) -> None:
        received = self.clock()
        for raw in ticks:
            tick = to_tick(raw, self.registry)
            if tick is None:
                self.rejected_ticks += 1
                continue
            self.last_tick_at[tick.instrument] = received
            for b in self.builders:
                if b.instrument == tick.instrument:
                    for candle in b.on_tick(tick, received):
                        self.on_candle(candle)

    def flush(self) -> None:
        for b in self.builders:
            for candle in b.flush(self.clock()):
                self.on_candle(candle)

    def freshness(self, stale_after_seconds: float = 30) -> dict:
        now = self.clock()
        out = {}
        for instrument in {b.instrument for b in self.builders}:
            last = self.last_tick_at.get(instrument)
            age = (now - last).total_seconds() if last else None
            out[instrument.value] = {"age_seconds": age,
                                     "stale": age is None or age > stale_after_seconds}
        return out
