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


def test_login_callback_requires_dashboard_state_then_catches_up(kite, db):
    from urllib.parse import parse_qs, unquote, urlparse

    from fastapi.testclient import TestClient

    from app.main import create_app
    settings = Settings(_env_file=None, database_url=TEST_DB, kite_data_provider_enabled=True,
                        kite_api_key="PUBKEY", kite_api_secret="SECRET-XYZ",
                        api_viewer_token="v-1", api_operator_token="o-1")
    app = create_app(settings, db)
    app.state.kite = kite
    with TestClient(app) as c:
        # A login nobody started from the dashboard is not exchanged.
        r = c.get("/api/v1/providers/kite/callback?request_token=REQ&status=success",
                  follow_redirects=False)
        assert r.status_code == 400 and kite.state != "connected"
        assert c.get("/api/v1/providers/kite/login-url",
                     headers={"Authorization": "Bearer v-1"}).status_code == 403
        url = c.get("/api/v1/providers/kite/login-url",
                    headers={"Authorization": "Bearer o-1"}).json()["login_url"]
        state = parse_qs(unquote(parse_qs(urlparse(url).query)["redirect_params"][0]))["state"][0]
        # Seed a Kite-sourced series so the catch-up knows what to refresh.
        kite.connect("REQ", "t")
        kite.sync("NIFTY", "15m", 3, "t")
        kite.state = "configured"
        r = c.get(f"/api/v1/providers/kite/callback?request_token=REQ&status=success&state={state}",
                  follow_redirects=False)
        assert r.status_code == 200 and "Connected to Kite" in r.text
        assert kite.state == "connected"
        # The one-time state cannot be replayed.
        r = c.get(f"/api/v1/providers/kite/callback?request_token=REQ&state={state}",
                  follow_redirects=False)
        assert r.status_code == 400
        assert "cancelled" in c.get("/api/v1/providers/kite/callback?status=cancelled").text
        t = app.state.after_kite_connect()
        t.join(30)
        catch = kite.status()["last_catch_up"]
        assert "NIFTY:15m" in catch["series"] and "error" not in catch["series"]["NIFTY:15m"]
        assert app.state.live is None  # TEST mode: the live pipeline is not started
        assert "ACCESS-TOKEN-999" not in r.text
