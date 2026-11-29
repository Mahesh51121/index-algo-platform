"""PostgreSQL schema: the 22 tables of spec section 16."""
from datetime import date, datetime

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index,
                        Integer, MetaData, String, Text, UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {"ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_name)s",
          "ck": "ck_%(table_name)s_%(constraint_name)s",
          "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
          "pk": "pk_%(table_name)s"}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB, list: JSONB}


class _Id:
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


def _fk(target: str, **kw):
    return mapped_column(ForeignKey(target, ondelete=kw.pop("ondelete", "RESTRICT")), **kw)


class InstrumentRow(_Id, Base):
    __tablename__ = "instruments"
    symbol: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    exchange: Mapped[str] = mapped_column(String(10), default="NSE")
    provider_tokens: Mapped[dict] = mapped_column(default=dict)


class HistoricalCandle(_Id, Base):
    __tablename__ = "historical_candles"
    instrument_id: Mapped[int] = _fk("instruments.id")
    timeframe: Mapped[str] = mapped_column(String(4))
    timestamp: Mapped[datetime]
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    volume_semantics: Mapped[str] = mapped_column(String(30), default="unknown")
    source: Mapped[str] = mapped_column(String(40))
    is_complete: Mapped[bool] = mapped_column(Boolean, default=True)
    indicators: Mapped[dict | None]
    __table_args__ = (
        UniqueConstraint("instrument_id", "timeframe", "timestamp", name="uq_candle_identity"),
        CheckConstraint("high >= low AND high >= open AND high >= close AND low <= open "
                        "AND low <= close AND low > 0", name="ohlc"),
        CheckConstraint("volume IS NULL OR volume >= 0", name="volume"),
    )


class TradingSession(_Id, Base):
    __tablename__ = "trading_sessions"
    instrument_id: Mapped[int] = _fk("instruments.id")
    timeframe: Mapped[str] = mapped_column(String(4))
    session_date: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(20))  # regular | special
    expected_candles: Mapped[int] = mapped_column(Integer)
    actual_candles: Mapped[int] = mapped_column(Integer)
    missing: Mapped[list] = mapped_column(default=list)
    is_complete: Mapped[bool] = mapped_column(Boolean)
    summary: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (UniqueConstraint("instrument_id", "timeframe", "session_date",
                                       name="uq_session_identity"),)


class DataQualityEvent(_Id, Base):
    __tablename__ = "data_quality_events"
    instrument_id: Mapped[int | None] = _fk("instruments.id")
    timeframe: Mapped[str | None] = mapped_column(String(4))
    event_time: Mapped[datetime]
    kind: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (Index("ix_dq_lookup", "instrument_id", "timeframe", "event_time"),)


class Strategy(_Id, Base):
    __tablename__ = "strategies"
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    family: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text)


class StrategyConfig(_Id, Base):
    __tablename__ = "strategy_configs"
    strategy_id: Mapped[int] = _fk("strategies.id")
    instrument: Mapped[str] = mapped_column(String(20))
    timeframe: Mapped[str] = mapped_column(String(4))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    params: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (UniqueConstraint("strategy_id", "instrument", "timeframe",
                                       name="uq_strategy_scope"),)


class StrategyVersion(_Id, Base):
    __tablename__ = "strategy_versions"
    strategy_id: Mapped[int] = _fk("strategies.id")
    version: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict]
    config_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (UniqueConstraint("strategy_id", "version", name="uq_strategy_version"),
                      UniqueConstraint("strategy_id", "config_hash", name="uq_strategy_hash"))


class PatternDetection(_Id, Base):
    __tablename__ = "pattern_detections"
    instrument_id: Mapped[int] = _fk("instruments.id")
    timeframe: Mapped[str] = mapped_column(String(4))
    pattern_code: Mapped[str] = mapped_column(String(10))
    pattern_name: Mapped[str] = mapped_column(String(60))
    pattern_key: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str] = mapped_column(String(8))
    start_time: Mapped[datetime]
    detection_time: Mapped[datetime]
    completion_time: Mapped[datetime | None]
    breakout_time: Mapped[datetime | None]
    boundary_high: Mapped[float] = mapped_column(Float)
    boundary_low: Mapped[float] = mapped_column(Float)
    neckline: Mapped[float | None] = mapped_column(Float)
    invalidation_price: Mapped[float] = mapped_column(Float)
    quality_score: Mapped[float] = mapped_column(Float)
    evidence: Mapped[dict] = mapped_column(default=dict)
    lifecycle: Mapped[list] = mapped_column(default=list)
    lines: Mapped[list] = mapped_column(default=list)
    __table_args__ = (
        UniqueConstraint("instrument_id", "timeframe", "pattern_key", name="uq_pattern_identity"),
        Index("ix_pattern_time", "instrument_id", "timeframe", "detection_time"))


class CandlestickDetection(_Id, Base):
    __tablename__ = "candlestick_detections"
    instrument_id: Mapped[int] = _fk("instruments.id")
    timeframe: Mapped[str] = mapped_column(String(4))
    name: Mapped[str] = mapped_column(String(40))
    direction: Mapped[str] = mapped_column(String(8))
    candle_time: Mapped[datetime]
    evidence: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (
        UniqueConstraint("instrument_id", "timeframe", "name", "candle_time",
                         name="uq_candlestick_identity"),
        Index("ix_candlestick_time", "instrument_id", "timeframe", "candle_time"))


class PaperSession(_Id, Base):
    __tablename__ = "paper_sessions"
    name: Mapped[str] = mapped_column(String(80), default="")
    kind: Mapped[str] = mapped_column(String(8), default="live")  # live | replay
    mode: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(12))
    instrument: Mapped[str] = mapped_column(String(20), default="NIFTY")
    timeframe: Mapped[str] = mapped_column(String(4), default="15m")
    starting_capital: Mapped[float] = mapped_column(Float)
    config: Mapped[dict]
    config_hash: Mapped[str] = mapped_column(String(64), default="")
    source_backtest: Mapped[str | None] = mapped_column(String(36))
    replay_start: Mapped[datetime | None]
    replay_end: Mapped[datetime | None]
    origin: Mapped[datetime | None]          # first candle of the frame the engine indexes
    last_bar_time: Mapped[datetime | None]   # last completed candle processed
    state: Mapped[dict] = mapped_column(default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None]
    stopped_at: Mapped[datetime | None]
    __table_args__ = (Index("ix_paper_session_status", "status", "kind"),)


class SignalRow(_Id, Base):
    __tablename__ = "signals"
    instrument_id: Mapped[int] = _fk("instruments.id")
    timeframe: Mapped[str] = mapped_column(String(4))
    source_id: Mapped[str] = mapped_column(String(20))  # STR-xx or AGGREGATE
    signal_time: Mapped[datetime]
    action: Mapped[str] = mapped_column(String(4))
    direction: Mapped[str] = mapped_column(String(8))
    decision: Mapped[str] = mapped_column(String(60), default="")
    reference_price: Mapped[float] = mapped_column(Float)
    initial_sl: Mapped[float | None] = mapped_column(Float)
    targets: Mapped[list] = mapped_column(default=list)
    quality_score: Mapped[float | None] = mapped_column(Float)
    reasons: Mapped[list] = mapped_column(default=list)
    conflicts: Mapped[list] = mapped_column(default=list)
    dedupe_key: Mapped[str] = mapped_column(String(120), unique=True)
    __table_args__ = (Index("ix_signal_time", "signal_time"),)


class SignalEvidence(_Id, Base):
    __tablename__ = "signal_evidence"
    signal_id: Mapped[int] = _fk("signals.id", ondelete="CASCADE", index=True)
    kind: Mapped[str] = mapped_column(String(20))
    ref: Mapped[str] = mapped_column(String(60))
    direction: Mapped[str] = mapped_column(String(8))
    details: Mapped[dict] = mapped_column(default=dict)


class PaperTradeRow(_Id, Base):
    __tablename__ = "paper_trades"
    paper_session_id: Mapped[int] = _fk("paper_sessions.id")
    instrument_id: Mapped[int] = _fk("instruments.id")
    signal_id: Mapped[int | None] = _fk("signals.id")
    entry_key: Mapped[str] = mapped_column(String(160))
    trade_ref: Mapped[str | None] = mapped_column(String(20))
    strategy_code: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(10))
    quantity: Mapped[float] = mapped_column(Float)
    entry_time: Mapped[datetime | None]
    entry_price: Mapped[float | None] = mapped_column(Float)
    initial_sl: Mapped[float] = mapped_column(Float)
    current_sl: Mapped[float] = mapped_column(Float)
    targets: Mapped[list] = mapped_column(default=list)
    exit_time: Mapped[datetime | None]
    exit_price: Mapped[float | None] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0)
    __table_args__ = (UniqueConstraint("paper_session_id", "entry_key", name="uq_paper_entry"),
                      Index("ix_paper_status", "paper_session_id", "status"))


class BacktestRun(_Id, Base):
    __tablename__ = "backtest_runs"
    job_id: Mapped[str] = mapped_column(String(36), unique=True)
    status: Mapped[str] = mapped_column(String(12))
    mode: Mapped[str] = mapped_column(String(4))
    config: Mapped[dict]
    config_hash: Mapped[str] = mapped_column(String(64))
    data_hash: Mapped[str | None] = mapped_column(String(64))
    result_hash: Mapped[str | None] = mapped_column(String(64))
    progress: Mapped[float] = mapped_column(Float, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list] = mapped_column(default=list)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    __table_args__ = (Index("ix_backtest_status", "status", "created_at"),)


class BacktestTrade(_Id, Base):
    __tablename__ = "backtest_trades"
    run_id: Mapped[int] = _fk("backtest_runs.id", ondelete="CASCADE", index=True)
    trade_ref: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[str] = mapped_column(String(20))
    direction: Mapped[str] = mapped_column(String(8))
    entry_time: Mapped[datetime]
    exit_time: Mapped[datetime]
    entry_price: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float] = mapped_column(Float)
    quantity: Mapped[float] = mapped_column(Float)
    initial_sl: Mapped[float] = mapped_column(Float)
    net_pnl: Mapped[float] = mapped_column(Float)
    costs: Mapped[float] = mapped_column(Float)
    r_multiple: Mapped[float] = mapped_column(Float)
    exit_reason: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (UniqueConstraint("run_id", "trade_ref", name="uq_backtest_trade"),)


class TradeEvent(_Id, Base):
    """Append-only history for paper AND backtest trades (exactly one parent)."""
    __tablename__ = "trade_events"
    paper_trade_id: Mapped[int | None] = _fk("paper_trades.id", index=True)
    backtest_run_id: Mapped[int | None] = _fk("backtest_runs.id", ondelete="CASCADE", index=True)
    trade_ref: Mapped[str | None] = mapped_column(String(20))
    event_type: Mapped[str] = mapped_column(String(30))
    event_time: Mapped[datetime]
    sequence: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (
        CheckConstraint("(paper_trade_id IS NULL) <> (backtest_run_id IS NULL)",
                        name="one_parent"),
        Index("ix_trade_event_time", "event_time"))


class PortfolioSnapshot(_Id, Base):
    __tablename__ = "portfolio_snapshots"
    paper_session_id: Mapped[int] = _fk("paper_sessions.id")
    snapshot_time: Mapped[datetime]
    balance: Mapped[float] = mapped_column(Float)
    equity: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float)
    unrealized_pnl: Mapped[float] = mapped_column(Float)
    positions: Mapped[list] = mapped_column(default=list)
    __table_args__ = (Index("ix_snapshot_time", "paper_session_id", "snapshot_time"),)


class BacktestMetric(_Id, Base):
    __tablename__ = "backtest_metrics"
    run_id: Mapped[int] = _fk("backtest_runs.id", ondelete="CASCADE")
    scope: Mapped[str] = mapped_column(String(30))  # overall or source id
    metrics: Mapped[dict]
    equity_curve: Mapped[list] = mapped_column(default=list)
    drawdown_curve: Mapped[list] = mapped_column(default=list)
    __table_args__ = (UniqueConstraint("run_id", "scope", name="uq_metric_scope"),)


class ApplicationSetting(_Id, Base):
    __tablename__ = "application_settings"
    key: Mapped[str] = mapped_column(String(60), unique=True)
    value: Mapped[dict]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class AuditLog(_Id, Base):
    """Append-only: a database trigger (see migration) rejects UPDATE and DELETE."""
    __tablename__ = "audit_logs"
    actor: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(60))
    details: Mapped[dict] = mapped_column(default=dict)


class ProviderConnection(_Id, Base):
    __tablename__ = "provider_connections"
    provider: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    connected_at: Mapped[datetime | None]
    disconnected_at: Mapped[datetime | None]
    details: Mapped[dict] = mapped_column(default=dict)  # never credentials


class MarketDataEvent(_Id, Base):
    __tablename__ = "market_data_events"
    instrument_id: Mapped[int | None] = _fk("instruments.id")
    timeframe: Mapped[str | None] = mapped_column(String(4))
    event_type: Mapped[str] = mapped_column(String(30))
    event_time: Mapped[datetime]
    source: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (Index("ix_market_event_time", "event_time"),)
