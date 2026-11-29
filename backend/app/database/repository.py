"""All database access. Queries are parameterised through SQLAlchemy."""
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.enums import Instrument
from app.data.frames import make_frame
from app.data.providers.instrument_registry import INSTRUMENTS
from app.database import models as m


class Repository:
    def __init__(self, session: Session):
        self.s = session

    def instrument_id(self, symbol: Instrument) -> int:
        symbol = Instrument(symbol)
        found = self.s.scalar(select(m.InstrumentRow.id).where(
            m.InstrumentRow.symbol == symbol.value))
        if found:
            return found
        d = INSTRUMENTS[symbol]
        self.s.execute(insert(m.InstrumentRow).values(
            symbol=symbol.value, name=d.name, exchange=d.exchange, provider_tokens={}
        ).on_conflict_do_nothing())
        return self.s.scalar(select(m.InstrumentRow.id).where(
            m.InstrumentRow.symbol == symbol.value))

    # ---- candles ----
    def insert_candles(self, instrument, timeframe: str, df: pd.DataFrame, source: str,
                       volume_semantics: str = "unknown") -> tuple[int, list[dict]]:
        """Insert-only. Returns (inserted, conflicts). Stored candles are never overwritten."""
        if df.empty:
            return 0, []
        iid = self.instrument_id(instrument)
        rows = [{"instrument_id": iid, "timeframe": str(timeframe),
                 "timestamp": ts.to_pydatetime(), "open": r.open, "high": r.high, "low": r.low,
                 "close": r.close, "volume": None if pd.isna(r.volume) else r.volume,
                 "source": source, "volume_semantics": volume_semantics, "is_complete": True}
                for ts, r in zip(df.index, df.itertuples(index=False))]
        inserted: set = set()
        for i in range(0, len(rows), 2000):
            stmt = (insert(m.HistoricalCandle).values(rows[i:i + 2000])
                    .on_conflict_do_nothing(constraint="uq_candle_identity")
                    .returning(m.HistoricalCandle.timestamp))
            inserted.update(self.s.scalars(stmt))
        skipped = [r for r in rows if r["timestamp"] not in inserted]
        conflicts = []
        if skipped:
            old = self.load_candles(instrument, timeframe, skipped[0]["timestamp"],
                                    skipped[-1]["timestamp"])
            for r in skipped:
                prev = old.loc[pd.Timestamp(r["timestamp"])]
                if any(abs(prev[k] - r[k]) > 1e-9 for k in ("open", "high", "low", "close")):
                    conflicts.append({"timestamp": r["timestamp"].isoformat(),
                                      "stored_close": float(prev["close"]),
                                      "incoming_close": r["close"], "source": source})
        return len(inserted), conflicts

    def load_candles(self, instrument, timeframe: str, start: datetime | None = None,
                     end: datetime | None = None) -> pd.DataFrame:
        c = m.HistoricalCandle
        q = select(c.timestamp, c.open, c.high, c.low, c.close, c.volume).where(
            c.instrument_id == self.instrument_id(instrument), c.timeframe == str(timeframe),
            c.is_complete)
        if start:
            q = q.where(c.timestamp >= start)
        if end:
            q = q.where(c.timestamp <= end)
        rows = self.s.execute(q.order_by(c.timestamp)).all()
        frame = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
        return make_frame(frame, Instrument(instrument).value, str(timeframe))

    def upsert_session_status(self, instrument, timeframe: str, status, summary: dict) -> None:
        values = dict(instrument_id=self.instrument_id(instrument), timeframe=str(timeframe),
                      session_date=status.day, kind=status.kind,
                      expected_candles=status.expected, actual_candles=status.actual,
                      missing=status.missing, is_complete=status.complete, summary=summary)
        stmt = insert(m.TradingSession).values(**values)
        self.s.execute(stmt.on_conflict_do_update(
            constraint="uq_session_identity",
            set_={k: values[k] for k in ("expected_candles", "actual_candles", "missing",
                                         "is_complete", "summary")}))

    # ---- events and settings ----
    def quality_event(self, instrument, timeframe, kind: str, source: str, details: dict,
                      when: datetime, severity: str = "warning") -> None:
        self.s.add(m.DataQualityEvent(
            instrument_id=self.instrument_id(instrument) if instrument else None,
            timeframe=timeframe, event_time=when, kind=kind, severity=severity, source=source,
            details=details))

    def market_event(self, event: dict) -> None:
        self.s.add(m.MarketDataEvent(
            instrument_id=self.instrument_id(event["instrument"]) if event["instrument"] else None,
            timeframe=event["timeframe"], event_type=event["event_type"],
            event_time=datetime.fromisoformat(event["timestamp"]), source=event["source"],
            payload={"status": event["status"], "ref": event["ref"], **event["metadata"]}))

    def audit(self, actor: str, action: str, details: dict) -> None:
        self.s.add(m.AuditLog(actor=actor, action=action, details=details))

    def get_setting(self, key: str) -> dict | None:
        row = self.s.scalar(select(m.ApplicationSetting).where(m.ApplicationSetting.key == key))
        return row.value if row else None

    def set_setting(self, key: str, value: dict) -> None:
        stmt = insert(m.ApplicationSetting).values(key=key, value=value)
        self.s.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value}))


class AnalysisRepository(Repository):
    """Strategies, patterns, candlesticks and signals."""

    def seed_strategies(self, strategies) -> None:
        for s in strategies:
            self.s.execute(insert(m.Strategy).values(
                code=s.id, name=s.name, family=s.family, description=s.description
            ).on_conflict_do_nothing(index_elements=["code"]))

    def strategy_row(self, code: str) -> m.Strategy | None:
        return self.s.scalar(select(m.Strategy).where(m.Strategy.code == code))

    def strategy_config(self, code: str, instrument: str, timeframe: str) -> m.StrategyConfig | None:
        row = self.strategy_row(code)
        if row is None:
            return None
        return self.s.scalar(select(m.StrategyConfig).where(
            m.StrategyConfig.strategy_id == row.id, m.StrategyConfig.instrument == instrument,
            m.StrategyConfig.timeframe == timeframe))

    def save_strategy_config(self, code: str, instrument: str, timeframe: str, enabled: bool,
                             params: dict) -> dict:
        import hashlib
        import json
        row = self.strategy_row(code)
        values = dict(strategy_id=row.id, instrument=instrument, timeframe=timeframe,
                      enabled=enabled, params=params)
        self.s.execute(insert(m.StrategyConfig).values(**values).on_conflict_do_update(
            constraint="uq_strategy_scope", set_={"enabled": enabled, "params": params}))
        digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
        existing = self.s.scalar(select(m.StrategyVersion).where(
            m.StrategyVersion.strategy_id == row.id, m.StrategyVersion.config_hash == digest))
        if existing is None:
            last = self.s.scalar(select(func.max(m.StrategyVersion.version)).where(
                m.StrategyVersion.strategy_id == row.id)) or 0
            existing = m.StrategyVersion(strategy_id=row.id, version=last + 1, params=params,
                                         config_hash=digest)
            self.s.add(existing)
            self.s.flush()
        return {"version": existing.version, "config_hash": digest}

    def enabled_strategies(self, instrument: str, timeframe: str, all_ids: list[str]) -> dict:
        """{id: params} for enabled strategies (default: all enabled, default params)."""
        rows = self.s.execute(select(m.Strategy.code, m.StrategyConfig.enabled,
                                     m.StrategyConfig.params)
                              .join(m.StrategyConfig, m.StrategyConfig.strategy_id == m.Strategy.id)
                              .where(m.StrategyConfig.instrument == instrument,
                                     m.StrategyConfig.timeframe == timeframe)).all()
        configured = {code: (enabled, params) for code, enabled, params in rows}
        return {sid: configured.get(sid, (True, {}))[1] for sid in all_ids
                if configured.get(sid, (True, {}))[0]}

    def save_patterns(self, instrument, timeframe: str, patterns) -> int:
        iid = self.instrument_id(instrument)
        n = 0
        for p in patterns:
            values = dict(instrument_id=iid, timeframe=timeframe, pattern_code=p.pattern_id,
                          pattern_name=p.pattern_name, pattern_key=p.key,
                          status=p.lifecycle_status.value, direction=p.direction.value,
                          start_time=p.start_time, detection_time=p.detection_time,
                          completion_time=p.completion_time, breakout_time=p.breakout_time,
                          boundary_high=p.boundary_high, boundary_low=p.boundary_low,
                          neckline=p.neckline, invalidation_price=p.invalidation_price,
                          quality_score=p.quality_score, evidence=_json(p.evidence),
                          lifecycle=_json(p.history), lines=p.lines)
            update = {k: values[k] for k in ("status", "direction", "completion_time",
                                             "breakout_time", "neckline", "invalidation_price",
                                             "quality_score", "evidence", "lifecycle", "lines",
                                             "boundary_high", "boundary_low")}
            self.s.execute(insert(m.PatternDetection).values(**values).on_conflict_do_update(
                constraint="uq_pattern_identity", set_=update))
            n += 1
        return n

    def save_candlesticks(self, instrument, timeframe: str, rows: list[dict]) -> int:
        if not rows:
            return 0
        iid = self.instrument_id(instrument)
        values = [dict(instrument_id=iid, timeframe=timeframe, name=r["name"],
                       direction=r["direction"], candle_time=r["candle_time"],
                       evidence={**r["evidence"], "candles": r["candles"]}) for r in rows]
        inserted = 0
        for i in range(0, len(values), 2000):
            inserted += len(self.s.scalars(insert(m.CandlestickDetection).values(
                values[i:i + 2000]).on_conflict_do_nothing(
                constraint="uq_candlestick_identity").returning(m.CandlestickDetection.id)).all())
        return inserted

    def save_signal(self, signal, decision: str = "", votes: dict | None = None) -> int | None:
        """Insert-once by dedupe key; returns the row id (existing or new)."""
        key = (f"{signal.instrument}:{signal.timeframe}:{signal.strategy_id}:"
               f"{signal.timestamp.isoformat()}")
        values = dict(instrument_id=self.instrument_id(signal.instrument),
                      timeframe=str(signal.timeframe), source_id=signal.strategy_id,
                      signal_time=signal.timestamp, action=signal.action.value,
                      direction=signal.direction.value, decision=decision,
                      reference_price=signal.reference_price, initial_sl=signal.initial_sl,
                      targets=signal.targets, quality_score=signal.quality_score,
                      reasons=signal.reasons, conflicts=signal.conflicts, dedupe_key=key)
        new_id = self.s.scalar(insert(m.SignalRow).values(**values).on_conflict_do_nothing(
            index_elements=["dedupe_key"]).returning(m.SignalRow.id))
        if new_id is None:
            return self.s.scalar(select(m.SignalRow.id).where(m.SignalRow.dedupe_key == key))
        rows = [m.SignalEvidence(signal_id=new_id, kind="summary", ref=signal.strategy_id,
                                 direction=signal.direction.value,
                                 details=_json(signal.evidence))]
        for family, members in (votes or {}).items():
            for v in members:
                rows.append(m.SignalEvidence(
                    signal_id=new_id, kind=family, ref=str(v.get("source")),
                    direction={1: "LONG", -1: "SHORT"}.get(v.get("direction"), "NEUTRAL"),
                    details=_json(v)))
        self.s.add_all(rows)
        return new_id


def _json(value):
    """Make nested values JSON-safe (numpy, datetimes, tuples)."""
    import json
    from datetime import datetime as _dt

    def default(o):
        if isinstance(o, _dt):
            return o.isoformat()
        if hasattr(o, "item"):
            return o.item()
        return str(o)
    text = json.dumps(value, default=default)
    return json.loads(text.replace("NaN", "null").replace("Infinity", "null"))


class BacktestRepository(Repository):
    def create_run(self, job_id: str, mode: str, config: dict, config_hash: str) -> int:
        row = m.BacktestRun(job_id=job_id, status="QUEUED", mode=mode, config=config,
                            config_hash=config_hash, progress=0.0, warnings=[])
        self.s.add(row)
        self.s.flush()
        return row.id

    def claim_next(self) -> m.BacktestRun | None:
        row = self.s.scalar(select(m.BacktestRun).where(m.BacktestRun.status == "QUEUED")
                            .order_by(m.BacktestRun.id).with_for_update(skip_locked=True)
                            .limit(1))
        if row:
            row.status, row.started_at = "RUNNING", datetime.now(timezone.utc)
        return row

    def save_result(self, run: m.BacktestRun, result) -> None:
        run.data_hash, run.result_hash = result.data_hash, result.result_hash
        run.warnings = result.warnings
        rows = []
        for t in result.main.trades:
            rows.append(m.BacktestTrade(
                run_id=run.id, trade_ref=t["trade_ref"], source_id=t["source_id"],
                direction="LONG" if t["direction"] > 0 else "SHORT",
                entry_time=t["entry_time"], exit_time=t["exit_time"],
                entry_price=t["entry_price"], exit_price=t["exit_price"],
                quantity=t["quantity"], initial_sl=t["initial_sl"], net_pnl=t["net_pnl"],
                costs=t["costs"], r_multiple=t["r_multiple"], exit_reason=t["exit_reason"],
                detail=_json({k: t[k] for k in ("legs", "sl_history", "targets", "final_sl",
                                                "stop_method", "signal_time",
                                                "holding_bars", "gross_pnl")})))
        self.s.add_all(rows)
        events = [m.TradeEvent(backtest_run_id=run.id, trade_ref=e["trade_ref"],
                               event_type=e["event_type"],
                               event_time=datetime.fromisoformat(e["time"]),
                               sequence=e["sequence"], payload=_json(e["payload"]))
                  for e in result.main.events]
        for i in range(0, len(events), 5000):
            self.s.add_all(events[i:i + 5000])
            self.s.flush()
        scopes = {"overall": result.main, **result.breakdown}
        for scope, res in scopes.items():
            self.s.add(m.BacktestMetric(run_id=run.id, scope=scope, metrics=_json(res.metrics),
                                        equity_curve=res.equity_curve if scope == "overall" else [],
                                        drawdown_curve=res.drawdown_curve if scope == "overall" else []))
