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
from app.database.repository import AnalysisRepository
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
    app.include_router(ws_router)
    return app
