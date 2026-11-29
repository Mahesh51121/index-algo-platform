"""Background worker: runs queued backtests outside the API process.

SIGTERM/SIGINT: finish the current job, then exit (safe shutdown). Jobs left RUNNING by a
crashed worker are re-queued at startup.
"""
import signal
import time

from sqlalchemy import update

from app.config import get_settings
from app.core.logging import configure_logging, log_event
from app.core.enums import EventType
from app.data.calendar import default_calendar
from app.database import models as m
from app.database.repository import BacktestRepository
from app.database.session import make_session_factory, transaction
from app.services import execute_backtest


class Worker:
    def __init__(self, factory, calendar=None, poll_seconds: float = 2.0):
        self.factory, self.calendar = factory, calendar or default_calendar()
        self.poll_seconds = poll_seconds
        self.stopping = False

    def recover(self) -> int:
        with transaction(self.factory) as s:
            res = s.execute(update(m.BacktestRun).where(m.BacktestRun.status == "RUNNING")
                            .values(status="QUEUED", progress=0.0))
            return res.rowcount

    def process_one(self) -> bool:
        if self.advance_replay():
            return True
        with transaction(self.factory) as s:
            run = BacktestRepository(s).claim_next()
            run_id = run.id if run else None
        if run_id is None:
            return False
        execute_backtest(self.factory, run_id, self.calendar)
        return True

    def advance_replay(self, chunk: int = 500) -> bool:
        """Advance one historical paper replay by a chunk of candles. Small chunks let pause
        and stop take effect mid-replay; state is saved after every chunk."""
        from app.paper.engine import PaperEngine
        from app.paper.service import claim_replay
        session_id = claim_replay(self.factory)
        if session_id is None:
            return False
        try:
            PaperEngine(self.factory, session_id, self.calendar).process(max_bars=chunk)
        except Exception as exc:
            with transaction(self.factory) as s:
                row = s.get(m.PaperSession, session_id)
                row.status, row.error = "FAILED", f"{type(exc).__name__}: {exc}"[:2000]
        return True

    def stop(self, *_):
        self.stopping = True
        log_event(EventType.BACKTEST_COMPLETED, source="worker", status="shutdown_requested")

    def run_forever(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        self.recover()
        while not self.stopping:
            if not self.process_one():
                time.sleep(self.poll_seconds)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    Worker(make_session_factory(settings.database_url)).run_forever()


if __name__ == "__main__":
    main()
