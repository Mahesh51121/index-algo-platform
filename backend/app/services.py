"""Application services shared by the API and the worker."""
import hashlib
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from app.backtesting.engine import BacktestConfig, BacktestEngine
from app.config import Settings
from app.core.enums import AppMode, EventType, Instrument, Timeframe
from app.core.exceptions import InsufficientHistoryError, ProviderAuthError, ProviderError
from app.core.logging import log_event
from app.data.calendar import ExchangeCalendar
from app.data.ingestion import ingest
from app.data.memory_store import SessionMemory
from app.database.repository import AnalysisRepository, BacktestRepository, Repository, _json
from app.database.session import transaction
from app.database import models as m
from app.patterns.candlesticks import detections
from app.patterns.registry import PatternEngine
from app.signals.aggregator import NONE, analyse
from app.signals.models import AggregationConfig
from app.strategies.registry import registry

OTHER = {Instrument.NIFTY: Instrument.BANKNIFTY, Instrument.BANKNIFTY: Instrument.NIFTY}


from app.options.paper import OPTIONS_REFERENCE_KEY  # noqa: E402  (one definition)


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


def submit_validation(factory, config: BacktestConfig, spec, mode: AppMode, actor: str) -> str:
    """Queue a train/validation/test or rolling walk-forward job on the same worker queue."""
    job = str(uuid.uuid4())
    stored = {**config.model_dump(mode="json"), "validation": spec.model_dump(mode="json")}
    h = hashlib.sha256(json.dumps(stored, sort_keys=True).encode()).hexdigest()
    with transaction(factory) as s:
        BacktestRepository(s).create_run(job, mode.value, stored, h)
        Repository(s).audit(actor, "VALIDATION_SUBMITTED", {"job_id": job,
                                                            "method": spec.method})
    return job


def execute_validation(factory, run_id: int, calendar: ExchangeCalendar) -> None:
    from app.backtesting.engine import data_hash
    from app.backtesting.walk_forward import ValidationSpec, run_validation
    with transaction(factory) as s:
        run = s.get(m.BacktestRun, run_id)
        stored = dict(run.config)
        spec = ValidationSpec.model_validate(stored.pop("validation"))
        cfg = BacktestConfig.model_validate(stored)
        run.progress = 0.05
    try:
        with transaction(factory) as s:
            # The splits or folds define the periods; every stored candle is loaded.
            df, bench = load_with_benchmark(Repository(s), cfg.instrument, cfg.timeframe)
        if df.empty:
            raise InsufficientHistoryError("no stored candles for this instrument and timeframe")
        report = run_validation(cfg, spec, df, bench, calendar)
        with transaction(factory) as s:
            run = s.get(m.BacktestRun, run_id)
            run.data_hash = data_hash(df)
            run.result_hash = hashlib.sha256(json.dumps(report, sort_keys=True, default=str)
                                             .encode()).hexdigest()
            s.add(m.BacktestMetric(run_id=run.id, scope="validation", metrics=_json(report),
                                   equity_curve=[], drawdown_curve=[]))
            run.status, run.progress = "COMPLETED", 1.0
            run.finished_at = datetime.now(timezone.utc)
    except Exception as exc:  # recorded on the run; the worker keeps going
        with transaction(factory) as s:
            run = s.get(m.BacktestRun, run_id)
            run.status, run.error = "FAILED", f"{type(exc).__name__}: {exc}"[:2000]
            run.finished_at = datetime.now(timezone.utc)


def execute_backtest(factory, run_id: int, calendar: ExchangeCalendar) -> None:
    """Runs one claimed job. Progress is committed separately so the dashboard can follow it."""
    with transaction(factory) as s:
        config = dict(s.get(m.BacktestRun, run_id).config)
    if "validation" in config:
        return execute_validation(factory, run_id, calendar)
    cfg = BacktestConfig.model_validate(config)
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
            # Load candles before `start` too: they warm up indicators (no trades are taken
            # on them), so the first days of the range trade as a paper replay would.
            df, bench = load_with_benchmark(repo, cfg.instrument, cfg.timeframe, None, end)
            lower = repo.load_candles(cfg.instrument, cfg.intrabar_timeframe.value, start, end) \
                if cfg.intrabar_timeframe else None
        warmup_warning = None
        if start is not None:
            first = int(df.index.searchsorted(pd.Timestamp(start)))
            want = warmup_needed(list(cfg.strategies), cfg.strategy_params)
            df = df.iloc[max(0, first - want):]
            if bench is not None:
                bench = bench[bench.index >= df.index[0]] if len(df) else bench.iloc[:0]
            if first < want:
                warmup_warning = (f"only {first} of {want} warm-up bars stored before the start "
                                  "date: signals in the first sessions may differ")
        if df.empty or (start is not None and df.index[-1] < pd.Timestamp(start)):
            raise InsufficientHistoryError("no stored candles in the selected range")
        result = BacktestEngine(cfg, calendar).run(
            df, bench, lower_timeframe=lower if lower is not None and len(lower) else None,
            progress=progress, trade_from=pd.Timestamp(start) if start is not None else None)
        if warmup_warning:
            result.warnings.append(warmup_warning)
        options = None
        try:  # the same trades as index options; needs India VIX from a Kite login
            from app.options.paper import backtest_options
            tested = df.index if start is None else df.index[df.index >= pd.Timestamp(start)]
            sessions = len(set(tested.tz_convert("Asia/Kolkata").date))
            with transaction(factory) as s:
                options = backtest_options(
                    s, result.main.trades, result.analysis.frame["quality"].astype(float),
                    cfg.instrument.value, cfg.initial_capital, calendar, sessions)
        except Exception as exc:  # noqa: BLE001  (never fails the index backtest)
            result.warnings.append(f"options view not computed: {exc}"[:300])
        with transaction(factory) as s:
            run = s.get(m.BacktestRun, run_id)
            BacktestRepository(s).save_result(run, result)
            if options is not None:
                s.add(m.BacktestMetric(run_id=run.id, scope="options",
                                       metrics=_json(options), equity_curve=[],
                                       drawdown_curve=[]))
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
            out["last_catch_up"] = getattr(self, "last_catch_up", None)
        return out

    def login_url(self) -> str:
        self._require()
        return self.auth.login_url()

    LOGIN_STATE_SECONDS = 600

    def begin_login(self) -> str:
        """Login URL carrying a one-time state that the callback must present.

        Kite sends redirect_params back to the redirect URL with the request_token, so the
        callback can tell a login started from this dashboard from any other."""
        import secrets
        import time
        from urllib.parse import quote
        self._require()
        now = time.monotonic()
        state = secrets.token_urlsafe(24)
        with self.lock:
            self._login_states = {k: v for k, v in getattr(self, "_login_states", {}).items()
                                  if v > now}
            self._login_states[state] = now + self.LOGIN_STATE_SECONDS
        return f"{self.auth.login_url()}&redirect_params={quote(f'state={state}', safe='')}"

    def consume_state(self, state: str | None) -> bool:
        import time
        if not state:
            return False
        with self.lock:
            expiry = getattr(self, "_login_states", {}).pop(state, None)
        return expiry is not None and expiry > time.monotonic()

    def catch_up(self, pairs, days: int, actor: str) -> dict:
        """Sync recent history for each (instrument, timeframe); failures are reported, not raised."""
        out = {}
        for instrument, timeframe in pairs:
            key = f"{instrument}:{timeframe}"
            try:
                r = self.sync(Instrument(instrument), Timeframe(timeframe), days, actor)
                out[key] = {"inserted": r.get("inserted", 0),
                            "still_missing": len(r.get("recovery", {}).get("still_missing", []))}
            except Exception as exc:  # one series failing must not stop the others
                out[key] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        self.last_catch_up = {"time": datetime.now(timezone.utc).isoformat(), "series": out}
        return out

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

    def sync_options_reference(self, days: int, actor: str) -> dict:
        """Download India VIX 15m history (option volatility input) and the live NFO option
        list (lot sizes, strike steps, expiries) for NIFTY and BANKNIFTY. Stored in
        application_settings under OPTIONS_REFERENCE_KEY."""
        from app.data.providers.kite_provider import KITE_MAX_DAYS, chunk_ranges
        from app.core.constants import IST
        self._require()
        if self.state != "connected":
            raise ProviderAuthError("connect to Kite first")
        p = self.provider
        nse = p._call(self.client.instruments, "NSE")
        vix_rows = [r for r in nse if r.get("tradingsymbol") == "INDIA VIX"
                    and r.get("segment") == "INDICES"]
        if len(vix_rows) != 1:
            raise ProviderError(f"expected one INDIA VIX index, found {len(vix_rows)}")
        token = int(vix_rows[0]["instrument_token"])
        now = datetime.now(timezone.utc)
        naive = lambda d: d.astimezone(IST).replace(tzinfo=None)  # noqa: E731
        vix = {}
        for a, b in chunk_ranges(now - timedelta(days=days), now, KITE_MAX_DAYS[Timeframe.M15]):
            for r in p._call(self.client.historical_data, token, naive(a), naive(b), "15minute"):
                ts = pd.Timestamp(r["date"])
                ts = ts.tz_localize(IST) if ts.tzinfo is None else ts
                vix[ts.tz_convert("UTC").isoformat()] = float(r["close"])
        nfo = p._call(self.client.instruments, "NFO")
        with transaction(self.factory) as s:  # keep older VIX history; new bars win
            old = (Repository(s).get_setting(OPTIONS_REFERENCE_KEY) or {}).get("vix_15m", {})
        ref = {"fetched_at": now.isoformat(), "vix_15m": dict(sorted({**old, **vix}.items())),
               "underlyings": {}}
        for name in ("NIFTY", "BANKNIFTY"):
            opts = [r for r in nfo if r.get("name") == name
                    and r.get("instrument_type") in ("CE", "PE") and r.get("segment") == "NFO-OPT"]
            if not opts:
                raise ProviderError(f"no {name} options in the NFO instrument list")
            expiries = sorted({str(r["expiry"]) for r in opts})
            near = [r for r in opts if str(r["expiry"]) == expiries[0]]
            strikes = sorted({float(r["strike"]) for r in near})
            steps = np.diff(strikes)
            ref["underlyings"][name] = {
                "lot_size": int(pd.Series([int(r["lot_size"]) for r in opts]).mode()[0]),
                "strike_step": int(pd.Series(steps[steps > 0]).mode()[0]),
                "expiries": expiries[:8]}
        with transaction(self.factory) as s:
            repo = Repository(s)
            repo.set_setting(OPTIONS_REFERENCE_KEY, ref)
            repo.audit(actor, "KITE_OPTIONS_REFERENCE_SYNC", {"days": days,
                                                              "vix_bars": len(vix)})
        return {"vix_bars": len(ref["vix_15m"]), "vix_first": next(iter(ref["vix_15m"]), None),
                "vix_last": next(reversed(ref["vix_15m"]), None),
                "underlyings": ref["underlyings"]}

    def ticker_factory(self):
        from app.data.providers.kite_provider import make_ticker
        return make_ticker(self.settings.kite_api_key.get_secret_value(),
                           self.auth.require_token())

    def _require(self):
        if self.auth is None:
            raise ProviderError("Kite provider is disabled (KITE_DATA_PROVIDER_ENABLED=false)")
