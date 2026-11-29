"""Application services shared by the API and the worker."""
import threading
import uuid
from datetime import datetime, timedelta, timezone


from app.backtesting.engine import BacktestConfig, BacktestEngine
from app.config import Settings
from app.core.enums import AppMode, EventType, Instrument, Timeframe
from app.core.exceptions import InsufficientHistoryError, ProviderAuthError, ProviderError
from app.core.logging import log_event
from app.data.calendar import ExchangeCalendar
from app.data.ingestion import ingest
from app.data.memory_store import SessionMemory
from app.database.repository import AnalysisRepository, BacktestRepository, Repository
from app.database.session import transaction
from app.database import models as m
from app.patterns.candlesticks import detections
from app.patterns.registry import PatternEngine
from app.signals.aggregator import NONE, analyse
from app.signals.models import AggregationConfig
from app.strategies.registry import registry

OTHER = {Instrument.NIFTY: Instrument.BANKNIFTY, Instrument.BANKNIFTY: Instrument.NIFTY}


def load_with_benchmark(repo: Repository, instrument, timeframe, start=None, end=None):
    df = repo.load_candles(instrument, timeframe, start, end)
    bench = repo.load_candles(OTHER[Instrument(instrument)], timeframe, start, end)
    return df, (bench if len(bench) else None)


def warmup_needed(strategy_ids: list[str], params: dict | None = None) -> int:
    params = params or {}
    return max([registry.create(s, params.get(s)).warmup_bars() for s in strategy_ids] + [600])


def run_analysis(repo: AnalysisRepository, instrument, timeframe, *, start=None, end=None,
                 persist_last: int = 1, aggregation: AggregationConfig | None = None,
                 calendar: ExchangeCalendar, require_memory: bool = False,
                 now: datetime | None = None) -> dict:
    """Detect patterns/candlesticks and generate signals on stored candles; persist them.

    LIVE-style use (require_memory=True) refuses to run without 14 complete sessions and
    sufficient warm-up history.
    """
    instrument, timeframe = Instrument(instrument), Timeframe(timeframe)
    enabled = repo.enabled_strategies(instrument.value, timeframe.value, registry.ids())
    strategies = [registry.create(s, p) for s, p in enabled.items()]
    if require_memory:
        ready = SessionMemory(repo, calendar).readiness(
            instrument, timeframe, now or datetime.now(timezone.utc),
            warmup_needed(list(enabled), enabled))
        if not ready.ready:
            raise InsufficientHistoryError("; ".join(ready.reasons))
    df, bench = load_with_benchmark(repo, instrument, timeframe, start, end)
    if df.empty:
        raise InsufficientHistoryError("no stored candles for this selection")
    an = analyse(df, bench, strategies=strategies, pattern_engine=PatternEngine(),
                 config=aggregation, calendar=calendar)
    repo.market_event(log_event(EventType.INDICATOR_CALCULATED, instrument=instrument.value,
                                timeframe=timeframe.value, source="analysis", bars=len(df),
                                strategies=len(strategies)))
    repo.save_patterns(instrument, timeframe.value, an.patterns.patterns)
    repo.save_candlesticks(instrument, timeframe.value, detections(df, an.candles))
    saved = []
    for i in range(max(0, len(df) - persist_last), len(df)):
        agg = an.signal_at(i)
        saved.append(repo.save_signal(agg.signal, agg.decision, agg.votes))
        for s in agg.individual:
            if s.action.value != "HOLD":
                repo.save_signal(s, "INDIVIDUAL")
        if agg.decision != NONE:
            log_event(EventType.SIGNAL_GENERATED if agg.signal.action.value != "HOLD"
                      else EventType.SIGNAL_REJECTED, instrument=instrument.value,
                      timeframe=timeframe.value, timestamp=agg.signal.timestamp,
                      source="aggregator", status=agg.decision)
    kinds = {"DETECTED": EventType.PATTERN_DETECTED,
             "BREAKOUT_CONFIRMED": EventType.PATTERN_CONFIRMED,
             "INVALIDATED": EventType.PATTERN_INVALIDATED}
    for e in an.patterns.events:  # only lifecycle changes on the newly analysed bars
        if e.bar >= len(df) - persist_last and e.status.value in kinds:
            repo.market_event(log_event(
                kinds[e.status.value], instrument=instrument.value, timeframe=timeframe.value,
                timestamp=df.index[e.bar].to_pydatetime(), source="pattern_engine",
                ref=e.key, pattern=e.pattern_id, direction=e.direction.value))
    return {"bars": len(df), "patterns": len(an.patterns.patterns),
            "candlesticks": int(an.candles.to_numpy().sum()), "signals_saved": len(saved),
            "latest_decision": an.frame.decision.iloc[-1], "signal_ids": saved}


def submit_backtest(factory, config: BacktestConfig, mode: AppMode, actor: str) -> str:
    job = str(uuid.uuid4())
    with transaction(factory) as s:
        BacktestRepository(s).create_run(job, mode.value, config.model_dump(mode="json"),
                                         config.config_hash())
        Repository(s).audit(actor, "BACKTEST_SUBMITTED", {"job_id": job})
    return job


def execute_backtest(factory, run_id: int, calendar: ExchangeCalendar) -> None:
    """Runs one claimed job. Progress is committed separately so the dashboard can follow it."""
    with transaction(factory) as s:
        run = s.get(m.BacktestRun, run_id)
        cfg = BacktestConfig.model_validate(run.config)
    log_event(EventType.BACKTEST_STARTED, instrument=cfg.instrument.value,
              timeframe=cfg.timeframe.value, source="worker", ref=str(run_id))

    def progress(value: float):
        with transaction(factory) as s:
            s.get(m.BacktestRun, run_id).progress = round(value, 3)

    try:
        with transaction(factory) as s:
            repo = Repository(s)
            start = datetime.combine(cfg.start, datetime.min.time(), timezone.utc) \
                if cfg.start else None
            end = datetime.combine(cfg.end, datetime.max.time(), timezone.utc) \
                if cfg.end else None
            df, bench = load_with_benchmark(repo, cfg.instrument, cfg.timeframe, start, end)
            lower = repo.load_candles(cfg.instrument, cfg.intrabar_timeframe.value, start, end) \
                if cfg.intrabar_timeframe else None
        if df.empty:
            raise InsufficientHistoryError("no stored candles in the selected range")
        result = BacktestEngine(cfg, calendar).run(
            df, bench, lower_timeframe=lower if lower is not None and len(lower) else None,
            progress=progress)
        with transaction(factory) as s:
            run = s.get(m.BacktestRun, run_id)
            BacktestRepository(s).save_result(run, result)
            run.status, run.progress = "COMPLETED", 1.0
            run.finished_at = datetime.now(timezone.utc)
        log_event(EventType.BACKTEST_COMPLETED, instrument=cfg.instrument.value,
                  timeframe=cfg.timeframe.value, source="worker", ref=str(run_id),
                  trades=len(result.main.trades))
    except Exception as exc:  # recorded on the run; the worker keeps going
        with transaction(factory) as s:
            run = s.get(m.BacktestRun, run_id)
            run.status, run.error = "FAILED", f"{type(exc).__name__}: {exc}"[:2000]
            run.finished_at = datetime.now(timezone.utc)
        log_event(EventType.BACKTEST_COMPLETED, source="worker", ref=str(run_id),
                  status="failed", error=type(exc).__name__)


class KiteService:
    """Owns the Kite client and session. Nothing here is ever returned to the browser."""

    def __init__(self, settings: Settings, factory, calendar: ExchangeCalendar):
        self.settings, self.factory, self.calendar = settings, factory, calendar
        self.client = self.auth = self.provider = None
        self.lock = threading.Lock()
        self.state = "disabled" if not settings.kite_data_provider_enabled else "configured"
        if settings.kite_data_provider_enabled:
            from app.data.providers.authentication import KiteAuthManager
            from app.data.providers.instrument_registry import InstrumentRegistry
            from app.data.providers.kite_provider import KiteProvider, ReadOnlyKiteConnect
            self.client = ReadOnlyKiteConnect(api_key=settings.kite_api_key.get_secret_value())
            self.auth = KiteAuthManager(self.client, settings.kite_api_secret,
                                        settings.kite_access_token)
            self.provider = KiteProvider(self.client, InstrumentRegistry())

    def status(self) -> dict:
        out = {"enabled": self.settings.kite_data_provider_enabled, "state": self.state}
        if self.auth:
            out.update(self.auth.status())
            out["last_error"] = self.provider.last_error
        return out

    def login_url(self) -> str:
        self._require()
        return self.auth.login_url()

    def connect(self, request_token: str | None, actor: str) -> dict:
        self._require()
        with self.lock:
            if request_token:
                self.auth.complete_login(request_token)
            self.auth.require_token()
            self.provider.load_instruments()
            self.state = "connected"
        with transaction(self.factory) as s:
            s.add(m.ProviderConnection(provider="kite", status="connected",
                                       connected_at=datetime.now(timezone.utc),
                                       details={"actor": actor}))
            Repository(s).audit(actor, "KITE_CONNECTED", {})
        log_event(EventType.KITE_CONNECTED, source=actor)
        return self.status()

    def disconnect(self, actor: str) -> dict:
        self._require()
        with self.lock:
            self.auth.logout()
            self.state = "disconnected"
        with transaction(self.factory) as s:
            s.add(m.ProviderConnection(provider="kite", status="disconnected",
                                       disconnected_at=datetime.now(timezone.utc),
                                       details={"actor": actor}))
            Repository(s).audit(actor, "KITE_DISCONNECTED", {})
        log_event(EventType.KITE_DISCONNECTED, source=actor)
        return self.status()

    def sync(self, instrument, timeframe, days: int, actor: str) -> dict:
        """Fetch recent history and fill session memory (including gap recovery)."""
        self._require()
        if self.state != "connected":
            raise ProviderAuthError("connect to Kite first")
        now = datetime.now(timezone.utc)
        raw = self.provider.get_historical(instrument, timeframe, now - timedelta(days=days), now)
        with transaction(self.factory) as s:
            repo = Repository(s)
            out = ingest(repo, raw, instrument, timeframe, "kite", self.calendar,
                         self.provider.volume_semantics(instrument), now)
            out["recovery"] = SessionMemory(repo, self.calendar).recover(
                self.provider, instrument, timeframe, now)
            repo.audit(actor, "KITE_HISTORY_SYNC", {"instrument": str(instrument),
                                                    "timeframe": str(timeframe), "days": days})
        return out

    def ticker_factory(self):
        from app.data.providers.kite_provider import make_ticker
        return make_ticker(self.settings.kite_api_key.get_secret_value(),
                           self.auth.require_token())

    def _require(self):
        if self.auth is None:
            raise ProviderError("Kite provider is disabled (KITE_DATA_PROVIDER_ENABLED=false)")
