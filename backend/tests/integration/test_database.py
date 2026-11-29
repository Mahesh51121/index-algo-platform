from datetime import date, datetime

import pytest
from alembic import command
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.config import Settings
from app.core.constants import IST
from app.core.exceptions import ConfigurationError
from app.core.mode_manager import ModeManager
from app.data.ingestion import ingest
from app.data.memory_store import SessionMemory
from app.data.providers.base_provider import MarketDataProvider
from app.database import models as m
from app.database.repository import Repository
from app.database.session import make_session_factory, transaction
from tests.conftest import TEST_DB
from tests.synthetic import random_candles

NOW = datetime(2026, 11, 29, 14, tzinfo=IST)


def count(s, model):
    return s.scalar(select(func.count()).select_from(model))


def test_migration_round_trip_and_matches_models(db, alembic_cfg):
    command.check(alembic_cfg)
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    with transaction(db) as s:
        n = s.scalar(text("select count(*) from information_schema.tables where "
                          "table_schema='public' and table_name<>'alembic_version'"))
    assert n == 22


@pytest.mark.parametrize("sql", ["update audit_logs set actor='x'", "delete from audit_logs",
                                 "truncate audit_logs"])
def test_audit_log_is_append_only(db, sql):
    with transaction(db) as s:
        Repository(s).audit("t", "A", {})
    with pytest.raises(DBAPIError, match="append-only"):
        with transaction(db) as s:
            s.execute(text(sql))


def test_ingest_dedupe_revision_and_persistence_across_restart(db, calendar):
    df = random_candles(calendar, date(2026, 11, 6), date(2026, 11, 27))
    raw = df.reset_index()
    with transaction(db) as s:
        first = ingest(Repository(s), raw, "NIFTY", "15m", "test", calendar, now=NOW)
    changed = raw.copy()
    changed.loc[0, "close"] = changed.loc[0, "high"] = changed.loc[0, "high"] + 1
    with transaction(db) as s:
        second = ingest(Repository(s), changed, "NIFTY", "15m", "revised", calendar, now=NOW)
    assert first["inserted"] == len(df) and second["inserted"] == 0
    assert second["conflicts"] == 1
    restarted = make_session_factory(TEST_DB)  # new engine = application restart
    with transaction(restarted) as s:
        repo = Repository(s)
        stored = repo.load_candles("NIFTY", "15m")
        assert stored.close.iloc[0] == pytest.approx(df.close.iloc[0])  # never overwritten
        assert count(s, m.TradingSession) == 15  # 15 stored; none pruned
        kinds = set(s.scalars(select(m.MarketDataEvent.event_type)))
        assert {"DATA_RECEIVED", "CANDLE_VALIDATED", "SESSION_MEMORY_UPDATED"} <= kinds
        assert SessionMemory(repo, calendar).readiness("NIFTY", "15m", NOW).ready
        assert not SessionMemory(repo, calendar).readiness("BANKNIFTY", "15m", NOW).ready
        assert repo.load_candles("BANKNIFTY", "15m").empty
    restarted.kw["bind"].dispose()


def test_forming_candle_is_not_stored_and_longer_history_is_kept(db, calendar):
    df = random_candles(calendar, date(2026, 3, 2), date(2026, 11, 27), tf="1d")
    with transaction(db) as s:
        r = ingest(Repository(s), df.reset_index(), "NIFTY", "1d", "t", calendar,
                   now=datetime(2026, 11, 27, 12, tzinfo=IST))
        assert r["unfinished_skipped"] == 1 and r["inserted"] == len(df) - 1
        assert len(Repository(s).load_candles("NIFTY", "1d")) > 150  # far more than 14


def test_gap_recovery_through_provider(db, calendar):
    full = random_candles(calendar, date(2026, 11, 6), date(2026, 11, 27))

    class Fake(MarketDataProvider):
        name = "fake"

        def volume_semantics(self, i):
            return "unknown"

        def get_historical(self, i, tf, start, end):
            part = full[(full.index >= start) & (full.index <= end)]
            return part[part.index.tz_convert(IST).date != date(2026, 11, 9)].reset_index()

    lossy = full[~full.index.tz_convert(IST).date.__eq__(date(2026, 11, 9))].iloc[:-5]
    with transaction(db) as s:
        repo = Repository(s)
        ingest(repo, lossy.reset_index(), "NIFTY", "15m", "t", calendar, now=NOW)
        out = SessionMemory(repo, calendar).recover(Fake(), "NIFTY", "15m", NOW)
        assert out == {"recovered": ["2026-11-27"], "still_missing": ["2026-11-09"]}
        assert count(s, m.DataQualityEvent) >= 1


def test_database_rejects_invalid_candle(db):
    with pytest.raises(DBAPIError):
        with transaction(db) as s:
            iid = Repository(s).instrument_id("NIFTY")
            s.add(m.HistoricalCandle(instrument_id=iid, timeframe="5m", timestamp=NOW, open=2,
                                     high=1, low=1, close=2, source="x"))


def test_mode_switching_is_confirmed_validated_and_audited(db):
    plain = Settings(_env_file=None)
    live_ready = Settings(_env_file=None, kite_data_provider_enabled=True, kite_api_key="k")
    with transaction(db) as s:
        mm = ModeManager(Repository(s), plain)
        assert mm.initialise() == "TEST"
        with pytest.raises(ConfigurationError):
            mm.switch("LIVE", "SWITCH TO LIVE", "u")      # Kite not configured
        ready = ModeManager(Repository(s), live_ready)
        with pytest.raises(ConfigurationError):
            ready.switch("LIVE", "yes", "u")              # wrong confirmation
        assert ready.current() == "TEST"
        assert ready.switch("LIVE", "SWITCH TO LIVE", "u") == "LIVE"
        mm.initialise()                                   # restart with env=TEST is recorded
        actions = [a.action for a in s.scalars(select(m.AuditLog).order_by(m.AuditLog.id))]
        assert actions == ["MODE_CHANGED", "MODE_CHANGE_REFUSED", "MODE_CHANGED",
                           "MODE_CHANGED"]
        mm.set_paused(True, "u")
        assert mm.paused()
