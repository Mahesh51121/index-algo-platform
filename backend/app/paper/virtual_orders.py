"""Virtual order book persistence: maps simulation events onto paper_trades and trade_events.

Entries are keyed by (paper session, signal key). The database's unique constraint is the
last line of defence against duplicate entries (replayed candles, reconnects, restarts).
"""
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.enums import EventType, TradeStatus
from app.core.logging import log_event
from app.database import models as m
from app.database.repository import Repository, _json


class VirtualOrderBook:
    def __init__(self, session, paper: m.PaperSession, strategy_label: str):
        self.s, self.paper, self.label = session, paper, strategy_label
        self.repo = Repository(session)
        self.signal_ids: dict[str, int] = {}  # signal key -> signals.id, set by the engine

    def _row(self, ref: str) -> m.PaperTradeRow | None:
        return self.s.scalar(select(m.PaperTradeRow).where(
            m.PaperTradeRow.paper_session_id == self.paper.id,
            m.PaperTradeRow.trade_ref == ref))

    def _trade_event(self, row, e: dict) -> None:
        self.s.add(m.TradeEvent(paper_trade_id=row.id, trade_ref=e["trade_ref"],
                                event_type=e["event_type"],
                                event_time=datetime.fromisoformat(e["time"]),
                                sequence=e["sequence"], payload=_json(e["payload"])))

    def apply(self, e: dict, closed: dict[str, dict]) -> None:
        kind, p, ref = e["event_type"], e["payload"], e["trade_ref"]
        common = dict(instrument=self.paper.instrument, timeframe=self.paper.timeframe,
                      timestamp=datetime.fromisoformat(e["time"]), source="paper",
                      ref=ref or p.get("key"), session=self.paper.id)
        log_event(EventType(kind), **common, **{k: v for k, v in p.items()
                                                if k in ("reason", "price", "new", "net_pnl")})
        if kind in ("SIGNAL_GENERATED", "SIGNAL_REJECTED"):
            self.repo.market_event({"instrument": self.paper.instrument,
                                    "timeframe": self.paper.timeframe, "event_type": kind,
                                    "timestamp": e["time"], "source": "paper", "status": "ok",
                                    "ref": p.get("key"),
                                    "metadata": {"paper_session": self.paper.id, **_json(p)}})
            return
        if kind == "SIMULATED_ENTRY":
            new_id = self.s.scalar(insert(m.PaperTradeRow).values(
                paper_session_id=self.paper.id,
                instrument_id=self.repo.instrument_id(self.paper.instrument),
                entry_key=p["key"], trade_ref=ref, strategy_code=self.label,
                signal_id=self.signal_ids.get(p["key"]),
                direction="LONG" if p["direction"] > 0 else "SHORT",
                status=TradeStatus.OPEN.value, quantity=p["quantity"],
                entry_time=datetime.fromisoformat(e["time"]), entry_price=p["price"],
                initial_sl=p["initial_sl"], current_sl=p["initial_sl"],
                targets=p["targets"], realized_pnl=-p["costs"], unrealized_pnl=0.0,
            ).on_conflict_do_nothing(constraint="uq_paper_entry").returning(m.PaperTradeRow.id))
            if new_id is None:  # same signal already entered: never a second position
                log_event(EventType.SIGNAL_REJECTED, **common, status="duplicate_entry")
                return
            self._trade_event(self.s.get(m.PaperTradeRow, new_id), e)
            return
        row = self._row(ref) if ref else None
        if row is None:
            return
        if kind == "SL_UPDATED":
            row.current_sl = p["new"]
        elif kind == "SIMULATED_EXIT" and p.get("partial"):
            row.realized_pnl += p["net_pnl"]
        elif kind == "SIMULATED_EXIT":
            t = closed[ref]
            row.status, row.exit_time = TradeStatus.CLOSED.value, t["exit_time"]
            row.exit_price, row.realized_pnl, row.unrealized_pnl = t["exit_price"], t["net_pnl"], 0.0
        self._trade_event(row, e)

    def mark_open(self, positions, close: float) -> None:
        for pos in positions:
            row = self._row(pos.ref)
            if row is not None:
                row.unrealized_pnl = pos.direction * (close - pos.entry_price) * pos.remaining
                row.current_sl = pos.trail.current
