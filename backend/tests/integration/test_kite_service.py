"""KiteService end-to-end with the SDK's network methods replaced by fakes."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import Settings
from app.core.constants import IST
from app.core.exceptions import ProviderAuthError
from app.data.providers.historical_provider import StoredHistoryProvider
from app.database import models as m
from app.database.repository import BacktestRepository, Repository
from app.database.session import transaction
from app.services import KiteService
from app.worker import Worker
from tests.conftest import TEST_DB
from tests.synthetic import random_candles

DUMP = [{"tradingsymbol": "NIFTY 50", "segment": "INDICES", "exchange": "NSE",
         "instrument_token": 256265},
        {"tradingsymbol": "NIFTY BANK", "segment": "INDICES", "exchange": "NSE",
         "instrument_token": 260105}]


@pytest.fixture()
def kite(db, calendar, monkeypatch):
    settings = Settings(_env_file=None, database_url=TEST_DB, kite_data_provider_enabled=True,
                        kite_api_key="PUBKEY", kite_api_secret="SECRET-XYZ")
    svc = KiteService(settings, db, calendar)
    history = random_candles(calendar, date(2026, 11, 2), date(2026, 11, 27), seed=4)
    client = svc.client
    monkeypatch.setattr(client, "generate_session",
                        lambda rt, api_secret: {"access_token": "ACCESS-TOKEN-999"})
    monkeypatch.setattr(client, "instruments", lambda exchange=None: DUMP)

    def historical(token, a, b, interval):
        a, b = a.replace(tzinfo=IST), b.replace(tzinfo=IST)
        part = history[(history.index >= a) & (history.index <= b)]
        return [{"date": t.tz_convert(IST).to_pydatetime(), "open": r.open, "high": r.high,
                 "low": r.low, "close": r.close, "volume": 0} for t, r in part.iterrows()]
    monkeypatch.setattr(client, "historical_data", historical)
    svc.provider.limiter.interval = 0
    return svc


def test_login_connect_sync_disconnect(kite, db):
    assert "PUBKEY" in kite.login_url()
    with pytest.raises(ProviderAuthError):
        kite.connect(None, "t")  # no session yet
    status = kite.connect("REQ", "t")
    assert status["state"] == "connected" and status["authenticated"]
    assert "ACCESS-TOKEN-999" not in str(status) and "SECRET-XYZ" not in str(status)
    out = kite.sync("NIFTY", "15m", 30, "t")
    assert out["inserted"] > 0 and out["recovery"]["still_missing"] == []
    with transaction(db) as s:
        stored = Repository(s).load_candles("NIFTY", "15m")
        assert stored.volume.isna().all()  # index volume 0 is stored as unavailable
        actions = [a.action for a in s.scalars(select(m.AuditLog))]
        assert {"KITE_CONNECTED", "KITE_HISTORY_SYNC"} <= set(actions)
    kite.client.session_expiry_hook()
    assert not kite.status()["authenticated"]
    assert kite.disconnect("t")["state"] == "disconnected"
    with pytest.raises(ProviderAuthError):
        kite.sync("NIFTY", "15m", 5, "t")


def test_stored_history_provider_and_worker_recovery(kite, db):
    kite.connect("REQ", "t")
    kite.sync("NIFTY", "15m", 30, "t")
    now = datetime.now(timezone.utc)
    df = StoredHistoryProvider(db).get_historical("NIFTY", "15m", now - timedelta(days=60), now)
    assert len(df) > 100 and list(df.columns)[:5] == ["timestamp", "open", "high", "low", "close"]
    with transaction(db) as s:
        rid = BacktestRepository(s).create_run("job-x", "TEST", {}, "h")
        s.get(m.BacktestRun, rid).status = "RUNNING"  # as if a worker crashed mid-run
    assert Worker(db).recover() == 1
    with transaction(db) as s:
        assert s.get(m.BacktestRun, rid).status == "QUEUED"
