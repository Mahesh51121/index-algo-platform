"""FastAPI application. This process never runs backtests (the worker does)."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (backtests, market, paper, patterns, providers, signals,
                            strategies, system)
from app.api.websocket import router as ws_router
from app.config import Settings, get_settings
from app.core.exceptions import PlatformError
from app.core.logging import configure_logging
from app.core.mode_manager import ModeManager
from app.data.calendar import default_calendar
from sqlalchemy import select

from app.core.enums import AppMode, EventType
from app.core.logging import log_event
from app.database import models as m
from app.database.repository import AnalysisRepository, Repository
from app.database.session import make_session_factory, transaction
from app.services import KiteService
from app.strategies.registry import registry


def create_app(settings: Settings | None = None, session_factory=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(settings.log_level)
        with transaction(app.state.session_factory) as s:
            repo = AnalysisRepository(s)
            repo.seed_strategies([registry.create(i) for i in registry.ids()])
            for inst in ("NIFTY", "BANKNIFTY"):
                repo.instrument_id(inst)
            ModeManager(repo, settings).initialise()
        yield
        if app.state.live:
            app.state.live.stop()

    app = FastAPI(title="Indian Index Research & Paper-Trading Platform", version="0.6.0",
                  description="Research and simulation only. No real-money order execution.",
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.session_factory = session_factory or make_session_factory(settings.database_url)
    app.state.calendar = default_calendar()
    app.state.kite = KiteService(settings, app.state.session_factory, app.state.calendar)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"])

    @app.exception_handler(PlatformError)
    async def platform_error(request: Request, exc: PlatformError):
        return JSONResponse({"detail": str(exc), "type": type(exc).__name__}, status_code=409)

    for r in (system, market, providers, strategies, patterns, signals, backtests, paper):
        app.include_router(r.router, prefix="/api/v1")
    app.include_router(paper.reports, prefix="/api/v1")
    app.state.live = None

    import threading
    live_lock = threading.Lock()

    def start_live():
        """Start the LIVE pipeline once (needs a connected Kite session)."""
        with live_lock:
            _start_live()

    def _start_live():
        if app.state.live is None:
            from app.paper.live import LivePipeline
            kite = app.state.kite
            app.state.live = LivePipeline(app.state.session_factory, app.state.calendar,
                                          kite.provider.registry, kite.ticker_factory)
        app.state.live.start()
    app.state.start_live = start_live

    def restart_live():
        """Replace the pipeline so its stream uses the current Kite access token."""
        with live_lock:
            if app.state.live is not None:
                app.state.live.stop()
                app.state.live = None
            _start_live()

    def catch_up_pairs(s) -> list[tuple[str, str]]:
        from sqlalchemy import select
        pairs = {(r.instrument, r.timeframe) for r in s.scalars(select(m.PaperSession).where(
            m.PaperSession.kind == "live", m.PaperSession.status.in_(("RUNNING", "PAUSED"))))}
        rows = s.execute(select(m.InstrumentRow.symbol, m.HistoricalCandle.timeframe).join(
            m.InstrumentRow, m.InstrumentRow.id == m.HistoricalCandle.instrument_id).where(
            m.HistoricalCandle.source == "kite").distinct()).all()
        return sorted(pairs | {(a, b) for a, b in rows})

    def after_kite_connect(days: int = 10):
        """After each Kite login: fill the history missed since the last run, then (in LIVE
        mode, with live paper sessions) start or restart the live pipeline. Runs in the
        background so the login returns at once."""
        def run():
            with transaction(app.state.session_factory) as s:
                pairs = catch_up_pairs(s)
                live_sessions = any(p for p in s.scalars(select(m.PaperSession).where(
                    m.PaperSession.kind == "live",
                    m.PaperSession.status.in_(("RUNNING", "PAUSED")))))
                mode = ModeManager(Repository(s), settings).current()
            app.state.kite.catch_up(pairs, days, "system:kite-login")
            try:  # India VIX + option lot sizes for the options view; never blocks trading
                app.state.kite.sync_options_reference(days, "system:kite-login")
            except Exception as exc:  # noqa: BLE001
                log_event(EventType.DATA_RECEIVED, source="system:kite-login",
                          status="options_reference_failed", error=type(exc).__name__)
            if mode == AppMode.LIVE and live_sessions:
                restart_live()
        t = threading.Thread(target=run, daemon=True, name="kite-after-connect")
        t.start()
        return t
    app.state.after_kite_connect = after_kite_connect
    app.include_router(ws_router)
    return app
