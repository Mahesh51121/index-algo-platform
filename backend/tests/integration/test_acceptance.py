"""Phase 9 acceptance: two live paper-trading mornings through the real application.

Kite's network calls are replaced by fakes at the SDK boundary (no credentials here), and the
live feed by candles handed to the pipeline; everything else is the production code path:
callback login, catch-up, sync, backtest on the worker, live session, live pipeline, trade log.
"""
from datetime import date, datetime
from urllib.parse import parse_qs, unquote, urlparse

from fastapi.testclient import TestClient

from app.config import Settings
from app.core.constants import IST
from app.core.models import Candle
from app.database import models as m
from app.database.session import transaction
from app.main import create_app
from app.worker import Worker
from tests.conftest import TEST_DB
from tests.integration.test_paper import FakeTicker
from tests.synthetic import random_candles

OP = {"Authorization": "Bearer op-1"}
DUMP = [{"tradingsymbol": "NIFTY 50", "segment": "INDICES", "exchange": "NSE",
         "instrument_token": 256265},
        {"tradingsymbol": "NIFTY BANK", "segment": "INDICES", "exchange": "NSE",
         "instrument_token": 260105}]


def login(c) -> None:
    url = c.get("/api/v1/providers/kite/login-url", headers=OP).json()["login_url"]
    state = parse_qs(unquote(parse_qs(urlparse(url).query)["redirect_params"][0]))["state"][0]
    r = c.get(f"/api/v1/providers/kite/callback?request_token=RT&status=success&state={state}")
    assert r.status_code == 200 and "Connected to Kite" in r.text
    assert "SECRET-XYZ" not in r.text and "ACCESS" not in r.text


def test_two_live_paper_trading_mornings(db, calendar, monkeypatch):
    full = random_candles(calendar, date(2026, 6, 1), date(2026, 11, 27), seed=91)
    hist, live = full[full.index < "2026-11-20"], full[full.index >= "2026-11-20"]
    settings = Settings(_env_file=None, database_url=TEST_DB, app_mode="LIVE",
                        live_market_data_enabled=True, kite_data_provider_enabled=True,
                        kite_api_key="PUBKEY", kite_api_secret="SECRET-XYZ",
                        api_viewer_token="v-1", api_operator_token="op-1")
    app = create_app(settings, db)
    kite = app.state.kite
    tokens = iter(["ACCESS-DAY-1", "ACCESS-DAY-2"])
    monkeypatch.setattr(kite.client, "generate_session",
                        lambda rt, api_secret: {"access_token": next(tokens)})
    monkeypatch.setattr(kite.client, "instruments", lambda exchange=None: DUMP)

    def historical(token, a, b, interval):
        a, b = a.replace(tzinfo=IST), b.replace(tzinfo=IST)
        part = hist[(hist.index >= a) & (hist.index <= b)]
        return [{"date": t.tz_convert(IST).to_pydatetime(), "open": r.open, "high": r.high,
                 "low": r.low, "close": r.close, "volume": 0} for t, r in part.iterrows()]
    monkeypatch.setattr(kite.client, "historical_data", historical)
    monkeypatch.setattr(kite.provider.limiter, "interval", 0)
    tickers = []
    monkeypatch.setattr(kite, "ticker_factory", lambda: tickers.append(FakeTicker()) or tickers[-1])

    with TestClient(app) as c:
        assert c.get("/api/v1/system/mode", headers=OP).json()["mode"] == "LIVE"
        # Morning 1: log in, load history, check readiness.
        login(c)
        app.state.after_kite_connect().join(30)
        r = c.post("/api/v1/providers/kite/sync", headers=OP,
                   json={"instrument": "NIFTY", "timeframe": "15m", "days": 200})
        assert r.status_code == 200 and r.json()["inserted"] > 0
        app.state.after_kite_connect().join(30)
        status = {(s["instrument"], s["timeframe"]): s
                  for s in c.get("/api/v1/market/status", headers=OP).json()["series"]}
        # Readiness is judged against today's calendar (29 Nov), and the fake history stops on
        # 19 Nov, so the status honestly says not ready; the engine still gates each candle on
        # the 14 sessions before *that* candle, which the history covers.
        nifty = status[("NIFTY", "15m")]
        assert nifty["complete_sessions_stored"] >= 14 and not nifty["live_ready"]

        # Test the configuration on history, then trade it live on paper.
        job = c.post("/api/v1/backtests", headers=OP, json={
            "instrument": "NIFTY", "timeframe": "15m", "signal_source": "STR-07",
            "per_source_breakdown": False}).json()["job_id"]
        assert Worker(app.state.session_factory).process_one()
        r = c.post("/api/v1/paper/sessions", headers=OP, json={
            "name": "live NIFTY ORB", "kind": "live", "from_backtest": job})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        with transaction(db) as s:  # the session began before the candles we feed
            s.get(m.PaperSession, sid).started_at = datetime(2026, 11, 20, tzinfo=IST)
        first = app.state.live
        assert first is not None and first.running and len(tickers) == 1

        # The live feed delivers completed candles for the following week.
        for ts, row in live.iterrows():
            first.handle(Candle(instrument="NIFTY", timeframe="15m",
                                timestamp=ts.to_pydatetime(), open=row.open, high=row.high,
                                low=row.low, close=row.close, source="kite_stream"))
        log = c.get("/api/v1/paper/trade-log?kind=live", headers=OP).json()
        assert log["summary"]["trades"] > 0
        assert {t["session_id"] for t in log["trades"]} == {sid}
        assert all(t["simulated"] for t in log["trades"])
        assert all(t["exit_reasons"] for t in log["trades"] if t["status"] == "CLOSED")
        # Intraday: nothing is carried past a session's end.
        assert log["summary"]["open"] == 0
        report = c.get(f"/api/v1/reports/test-vs-paper?session_id={sid}", headers=OP)
        assert report.status_code == 200

        # Morning 2: yesterday's token has expired; logging in again restarts the live feed
        # with the new session and catches up on the series that are stored from Kite.
        kite.auth.mark_expired()
        assert c.get("/api/v1/providers/kite/status", headers=OP).json()["session_expired"]
        login(c)
        app.state.after_kite_connect().join(30)
        assert app.state.live is not first and app.state.live.running and not first.running
        assert len(tickers) >= 2
        catch = c.get("/api/v1/providers/kite/status", headers=OP).json()["last_catch_up"]
        assert "NIFTY:15m" in catch["series"] and "error" not in catch["series"]["NIFTY:15m"]

        # Nothing in any response carries a credential or an access token.
        for path in ("/api/v1/providers/kite/status", "/api/v1/system/configuration",
                     "/api/v1/paper/live/status", f"/api/v1/paper/sessions/{sid}"):
            text = c.get(path, headers=OP).text
            assert "SECRET-XYZ" not in text and "ACCESS-DAY" not in text
        with transaction(db) as s:
            actions = [a.action for a in s.query(m.AuditLog)]
        assert actions.count("KITE_CONNECTED") >= 2
