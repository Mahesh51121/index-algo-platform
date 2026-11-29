"""End-to-end through HTTP and WebSockets on a real PostgreSQL schema."""
import io
from datetime import date

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from sqlalchemy import func, select

from app.config import Settings
from app.core.constants import IST
from app.database import models as m
from app.database.session import transaction
from app.main import create_app
from app.worker import Worker
from tests.conftest import TEST_DB
from tests.synthetic import random_candles

VIEW, OP = "viewer-token-123", "operator-token-456"


def csv_bytes(df) -> bytes:
    out = df.copy()
    out.index = out.index.tz_convert(IST).tz_localize(None)
    return out.reset_index().to_csv(index=False).encode()


@pytest.fixture()
def client(db, calendar):
    settings = Settings(_env_file=None, database_url=TEST_DB, api_viewer_token=VIEW,
                        api_operator_token=OP, kite_api_secret="KITESECRET")
    app = create_app(settings, db)
    with TestClient(app) as c:
        c.factory = db
        yield c


def h(token=OP):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def loaded(client, calendar):
    for inst, seed, price in (("NIFTY", 1, 20000), ("BANKNIFTY", 2, 48000)):
        df = random_candles(calendar, date(2026, 8, 3), date(2026, 11, 27), seed=seed,
                            price=price, instrument=inst)
        r = client.post("/api/v1/market/import", headers=h(),
                        files={"file": ("x.csv", io.BytesIO(csv_bytes(df)), "text/csv")},
                        data={"instrument": inst, "timeframe": "15m"})
        assert r.status_code == 200, r.text
        assert r.json()["accepted"] == len(df) and r.json()["inserted"] == len(df)
    return client


def test_auth_roles_and_open_health(client):
    assert client.get("/api/v1/system/health").status_code == 200
    assert client.get("/api/v1/system/mode").status_code == 401
    assert client.get("/api/v1/system/mode", headers=h("wrong")).status_code == 401
    assert client.get("/api/v1/system/mode", headers=h(VIEW)).status_code == 200
    r = client.post("/api/v1/system/pause", headers=h(VIEW))
    assert r.status_code == 403


def test_mode_switch_requires_confirmation_and_valid_config(client):
    mode = client.get("/api/v1/system/mode", headers=h(VIEW)).json()
    assert mode["mode"] == "TEST" and mode["real_money_execution"] is False
    bad = client.post("/api/v1/system/mode", headers=h(),
                      json={"mode": "LIVE", "confirmation": "yes"})
    assert bad.status_code == 409 and "SWITCH TO LIVE" in bad.json()["detail"]
    blocked = client.post("/api/v1/system/mode", headers=h(),
                          json={"mode": "LIVE", "confirmation": "SWITCH TO LIVE"})
    assert blocked.status_code == 409 and "KITE" in blocked.json()["detail"]
    audit = client.get("/api/v1/system/audit", headers=h(VIEW)).json()
    assert [a["action"] for a in audit][:2] == ["MODE_CHANGE_REFUSED", "MODE_CHANGED"]
    assert client.post("/api/v1/system/pause", headers=h()).json() == {"paused": True}
    paused = client.post("/api/v1/signals/generate", headers=h(),
                         json={"instrument": "NIFTY", "timeframe": "15m"})
    assert paused.status_code == 409 and "paused" in paused.json()["detail"]
    assert client.post("/api/v1/system/resume", headers=h(),
                       json={"confirmation": "no"}).status_code == 400
    assert client.post("/api/v1/system/resume", headers=h(),
                       json={"confirmation": "RESUME"}).json() == {"paused": False}


def test_no_secret_ever_appears_in_responses(client):
    for path in ("/api/v1/system/configuration", "/api/v1/system/status",
                 "/api/v1/providers/status", "/api/v1/providers/kite/status"):
        body = client.get(path, headers=h(VIEW)).text
        for secret in (OP, VIEW, "KITESECRET", "postgresql"):
            assert secret not in body, (path, secret)


def test_kite_disabled_is_reported_not_faked(client):
    assert client.get("/api/v1/providers/kite/status", headers=h(VIEW)).json()["enabled"] is False
    r = client.post("/api/v1/providers/kite/connect", headers=h(), json={})
    assert r.status_code == 409 and "disabled" in r.json()["detail"]


def test_import_validation_and_market_endpoints(loaded):
    c = loaded
    bad = b"timestamp,open,high,low,close\n2026-11-28 09:15,1,2,1,2\n2026-11-27 09:16,1,0.5,1,1\n"
    r = c.post("/api/v1/market/import", headers=h(),
               files={"file": ("b.csv", io.BytesIO(bad), "text/csv")},
               data={"instrument": "NIFTY", "timeframe": "15m"})
    assert r.json()["accepted"] == 0 and r.json()["rejected"] == {
        "non_trading_day": 1, "ohlc_inconsistent": 1}
    candles = c.get("/api/v1/market/candles", headers=h(VIEW),
                    params={"instrument": "NIFTY", "timeframe": "15m", "limit": 5}).json()
    assert len(candles["candles"]) == 5 and candles["candles"][-1]["time_ist"].endswith("+05:30")
    status = c.get("/api/v1/market/status", headers=h(VIEW)).json()
    nifty = next(s for s in status["series"] if s["instrument"] == "NIFTY" and
                 s["timeframe"] == "15m")
    assert nifty["complete_sessions_stored"] >= 14
    ind = c.get("/api/v1/market/indicators", headers=h(VIEW),
                params={"instrument": "NIFTY", "timeframe": "15m", "names": ["RSI_14", "VWAP"],
                        "limit": 50}).json()
    assert len(ind["times"]) == 50 and all(v is not None for v in
                                           ind["indicators"]["RSI_14"]["columns"]["RSI_14"])
    sessions = c.get("/api/v1/market/sessions", headers=h(VIEW),
                     params={"instrument": "NIFTY", "timeframe": "15m"}).json()
    assert sessions[0]["date"] == "2026-11-27" and sessions[0]["complete"]
    dq = c.get("/api/v1/market/data-quality", headers=h(VIEW)).json()
    assert any(e["kind"].startswith("rejected:") for e in dq)


def test_patterns_and_signals_pipeline(loaded):
    c = loaded
    r = c.post("/api/v1/signals/generate", headers=h(),
               json={"instrument": "NIFTY", "timeframe": "15m", "persist_last": 300})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["patterns"] > 0 and out["signals_saved"] == 300
    again = c.post("/api/v1/signals/generate", headers=h(),
                   json={"instrument": "NIFTY", "timeframe": "15m", "persist_last": 300}).json()
    assert again["signal_ids"] == out["signal_ids"]  # idempotent, no duplicates
    with transaction(c.factory) as s:
        n_patterns = s.scalar(select(func.count()).select_from(m.PatternDetection))
    assert n_patterns == out["patterns"]
    detected = c.get("/api/v1/patterns/detected", headers=h(VIEW),
                     params={"instrument": "NIFTY", "timeframe": "15m"}).json()
    one = c.get(f"/api/v1/patterns/{detected[0]['id']}", headers=h(VIEW)).json()
    assert one["lifecycle"][0]["status"] == "DETECTED" and "lines" in one
    stats = c.get("/api/v1/patterns/statistics", headers=h(VIEW)).json()
    assert sum(s["detected"] for s in stats) == n_patterns
    sticks = c.get("/api/v1/patterns/candlesticks", headers=h(VIEW),
                   params={"instrument": "NIFTY", "timeframe": "15m"}).json()
    assert sticks
    signals = c.get("/api/v1/signals", headers=h(VIEW),
                    params={"source": "AGGREGATE", "actionable_only": True}).json()
    assert signals and all(s["action"] != "HOLD" for s in signals)
    detail = c.get(f"/api/v1/signals/{signals[0]['id']}", headers=h(VIEW)).json()
    assert detail["reasons"] and detail["evidence"]
    assert "not a probability" in detail["quality_note"]
    latest = c.get("/api/v1/signals/latest", headers=h(VIEW)).json()
    assert latest[0]["source"] == "AGGREGATE"
    assert isinstance(c.get("/api/v1/signals/conflicts", headers=h(VIEW)).json(), list)


def test_strategy_config_versions_and_evaluate(loaded):
    c = loaded
    assert len(c.get("/api/v1/strategies", headers=h(VIEW)).json()) == 16
    bad = c.patch("/api/v1/strategies/STR-01/config", headers=h(),
                  json={"instrument": "NIFTY", "timeframe": "15m", "params": {"fast": 99}})
    assert bad.status_code == 422
    body = {"instrument": "NIFTY", "timeframe": "15m", "params": {"fast": 5}}
    v1 = c.patch("/api/v1/strategies/STR-01/config", headers=h(), json=body).json()
    v1b = c.patch("/api/v1/strategies/STR-01/config", headers=h(), json=body).json()
    v2 = c.patch("/api/v1/strategies/STR-01/config", headers=h(),
                 json={**body, "params": {"fast": 7}}).json()
    assert v1["version"] == v1b["version"] == 1 and v2["version"] == 2
    sig = c.post("/api/v1/strategies/STR-01/evaluate", headers=h(),
                 json={"instrument": "NIFTY", "timeframe": "15m"}).json()
    assert sig["strategy_id"] == "STR-01" and sig["reasons"]
    off = c.patch("/api/v1/strategies/STR-02/config", headers=h(),
                  json={"instrument": "NIFTY", "timeframe": "15m", "enabled": False}).json()
    assert off["enabled"] is False


def test_backtest_queue_worker_results_and_websocket(loaded):
    c = loaded
    bad = c.post("/api/v1/backtests", headers=h(), json={"strategies": ["STR-99"]})
    assert bad.status_code == 422
    cfg = {"instrument": "NIFTY", "timeframe": "15m", "strategies": ["STR-01", "STR-05", "STR-07"],
           "start": "2026-08-03", "end": "2026-11-27"}
    job = c.post("/api/v1/backtests", headers=h(), json=cfg).json()["job_id"]
    assert c.get(f"/api/v1/backtests/{job}", headers=h(VIEW)).json()["status"] == "QUEUED"
    assert Worker(c.factory).process_one() and not Worker(c.factory).process_one()
    run = c.get(f"/api/v1/backtests/{job}", headers=h(VIEW)).json()
    assert run["status"] == "COMPLETED", run["error"]
    assert run["metrics"]["total_trades"] > 0 and set(run["breakdown"]) >= {"STR-01", "patterns"}
    trades = c.get(f"/api/v1/backtests/{job}/trades", headers=h(VIEW)).json()
    assert len(trades) == run["metrics"]["total_trades"] and trades[0]["legs"]
    events = c.get(f"/api/v1/backtests/{job}/events", headers=h(VIEW),
                   params={"trade_ref": trades[0]["trade_ref"]}).json()
    assert events[0]["type"] == "SIMULATED_ENTRY" and events[-1]["type"] == "SIMULATED_EXIT"
    eq = c.get(f"/api/v1/backtests/{job}/equity", headers=h(VIEW)).json()
    assert eq["equity"] and eq["drawdown"]
    bad_tf = c.post("/api/v1/backtests", headers=h(), json={**cfg, "intrabar_timeframe": "1h"})
    assert bad_tf.status_code == 422
    job2 = c.post("/api/v1/backtests", headers=h(), json=cfg).json()["job_id"]
    Worker(c.factory).process_one()
    run2 = c.get(f"/api/v1/backtests/{job2}", headers=h(VIEW)).json()
    assert run2["result_hash"] == run["result_hash"]  # reproducible
    with c.websocket_connect(f"/ws/v1/backtests/{job}") as ws:
        ws.send_json({"type": "auth", "token": VIEW})
        assert ws.receive_json()["event_type"] == "AUTHENTICATED"
        msg = ws.receive_json()
        assert msg["event_type"] == "BACKTEST_PROGRESS" and msg["payload"]["status"] == "COMPLETED"
        assert {"event_id", "sequence", "timestamp", "instrument", "timeframe"} <= set(msg)
    assert c.delete(f"/api/v1/backtests/{job2}", headers=h()).json() == {"deleted": job2}
    assert c.get(f"/api/v1/backtests/{job2}", headers=h(VIEW)).status_code == 404
    perf = c.get("/api/v1/strategies/STR-05/performance", headers=h(VIEW)).json()
    assert perf["backtests"][0]["metrics"]["total_trades"] >= 0


def test_failed_backtest_is_recorded(client):
    job = client.post("/api/v1/backtests", headers=h(),
                      json={"instrument": "NIFTY", "timeframe": "1d"}).json()["job_id"]
    Worker(client.factory).process_one()
    run = client.get(f"/api/v1/backtests/{job}", headers=h(VIEW)).json()
    assert run["status"] == "FAILED" and "no stored candles" in run["error"]


def test_websocket_rejects_bad_auth_and_streams_signals_in_order(loaded):
    c = loaded
    with c.websocket_connect("/ws/v1/signals") as ws:
        ws.send_json({"type": "auth", "token": "nope"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    c.post("/api/v1/signals/generate", headers=h(),
           json={"instrument": "NIFTY", "timeframe": "15m", "persist_last": 3})
    with c.websocket_connect("/ws/v1/signals?after=0") as ws:
        ws.send_json({"type": "auth", "token": VIEW})
        ws.receive_json()
        first, second = ws.receive_json(), ws.receive_json()
        assert first["sequence"] < second["sequence"] and first["event_type"] == "SIGNAL"
        last_seen = second["sequence"]
    with c.websocket_connect(f"/ws/v1/signals?after={last_seen}") as ws:  # resume
        ws.send_json({"type": "auth", "token": VIEW})
        ws.receive_json()
        assert ws.receive_json()["sequence"] > last_seen


def test_paper_workflow_over_http(loaded):
    """Backtest -> saved config -> replay paper session -> positions, trades, portfolio,
    events, report, WebSocket, pause/stop and reset."""
    c = loaded
    cfg = {"instrument": "NIFTY", "timeframe": "15m", "strategies": ["STR-05", "STR-07"],
           "signal_source": "STR-07", "patterns": [], "candlesticks": []}
    job = c.post("/api/v1/backtests", headers=h(), json=cfg).json()["job_id"]
    Worker(c.factory).process_one()
    live = c.post("/api/v1/paper/sessions", headers=h(), json={"kind": "live", "config": cfg})
    assert live.status_code == 409  # needs a Kite connection (and LIVE mode)
    body = {"name": "replay", "kind": "replay", "from_backtest": job,
            "replay_start": "2026-10-01T00:00:00+05:30", "replay_end": "2026-11-27T23:00:00+05:30"}
    sid = c.post("/api/v1/paper/sessions", headers=h(), json=body).json()["id"]
    assert c.get(f"/api/v1/paper/sessions/{sid}", headers=h(VIEW)).json()["status"] == "QUEUED"
    while Worker(c.factory).process_one():
        pass
    s = c.get(f"/api/v1/paper/sessions/{sid}", headers=h(VIEW)).json()
    assert s["status"] == "COMPLETED" and s["reconciliation"]["consistent"]
    assert s["source_backtest"] == job
    trades = c.get("/api/v1/paper/trades", headers=h(VIEW), params={"session_id": sid}).json()
    assert trades and all(t["status"] == "CLOSED" for t in trades)
    assert c.get("/api/v1/paper/positions", headers=h(VIEW), params={"session_id": sid}).json() == []
    pf = c.get("/api/v1/paper/portfolio", headers=h(VIEW), params={"session_id": sid}).json()
    assert pf["starting_capital"] == 1_000_000 and pf["snapshots"]
    assert pf["realized_pnl"] == pytest.approx(sum(t["realized_pnl"] for t in trades), abs=0.1)
    ev = c.get(f"/api/v1/paper/sessions/{sid}/events", headers=h(VIEW)).json()
    assert ev[0]["type"] == "SIMULATED_ENTRY"
    report = c.get("/api/v1/reports/test-vs-paper", headers=h(VIEW),
                   params={"session_id": sid}).json()
    assert report["backtest"]["job_id"] == job and report["paper"]["total_trades"] == len(trades)
    with c.websocket_connect("/ws/v1/paper") as ws:
        ws.send_json({"type": "auth", "token": VIEW})
        ws.receive_json()
        msg = ws.receive_json()
        assert msg["payload"]["session_id"] == sid and msg["instrument"] == "NIFTY"
    sid2 = c.post("/api/v1/paper/sessions", headers=h(), json=body).json()["id"]
    assert c.post(f"/api/v1/paper/sessions/{sid2}/pause", headers=h()).json()["status"] == "PAUSED"
    assert not Worker(c.factory).advance_replay()   # paused replays are not advanced
    assert c.post(f"/api/v1/paper/sessions/{sid2}/resume", headers=h()).json()["status"] == "QUEUED"
    assert c.post("/api/v1/paper/reset", headers=h(), json={"confirmation": "no"}).status_code == 400
    assert c.post("/api/v1/paper/reset", headers=h(),
                  json={"confirmation": "RESET PAPER"}).json()["reset_sessions"] == [sid2]
    assert len(c.get("/api/v1/paper/trades", headers=h(VIEW), params={"session_id": sid}).json()) \
        == len(trades)  # history kept
    assert "PAPER_RESET" in [a["action"] for a in c.get("/api/v1/system/audit", headers=h(VIEW)).json()]


def test_validation_job_splits_and_rolling(loaded):
    c = loaded
    base = {"instrument": "NIFTY", "timeframe": "15m", "signal_source": "STR-01",
            "per_source_breakdown": False}
    grid = {"STR-01": {"fast": [5, 9], "slow": [21, 34]}}
    # Bad requests are refused before anything is queued.
    assert c.post("/api/v1/backtests/validation", headers=h(VIEW),
                  json={"base": base, "validation": {"grid": grid}}).status_code == 403
    for bad in ({"grid": {"STR-99": {"fast": [5]}}}, {"grid": {}},
                {"grid": {"STR-01": {"fast": list(range(2, 300))}}},
                {"grid": {"STR-05": {"period": [14]}}}):
        r = c.post("/api/v1/backtests/validation", headers=h(), json={"base": base,
                                                                     "validation": bad})
        assert r.status_code == 422, bad
    splits = {"training": {"start": "2026-08-03", "end": "2026-09-15"},
              "validation": {"start": "2026-09-16", "end": "2026-10-15"},
              "test": {"start": "2026-10-16", "end": "2026-11-27"}}
    job = c.post("/api/v1/backtests/validation", headers=h(), json={
        "base": base, "validation": {"method": "splits", "grid": grid, "splits": splits,
                                     "min_trades": 1, "warmup_bars": 200}}).json()["job_id"]
    assert Worker(c.factory).process_one()
    run = c.get(f"/api/v1/backtests/{job}", headers=h(VIEW)).json()
    assert run["status"] == "COMPLETED", run["error"]
    assert run["kind"] == "validation" and run["metrics"] is None
    report = run["breakdown"]["validation"]
    assert report["method"] == "splits" and report["coverage"]["test"]["available"]
    assert len(report["selection"]["candidates"]) == 4
    if report["selection"]["selected"] is not None:
        assert report["status"] in ("complete",) and report["test"]["params_hash"]
    # A validation run cannot seed a paper session: it has no single tested configuration.
    r = c.post("/api/v1/paper/sessions", headers=h(), json={
        "name": "x", "kind": "replay", "from_backtest": job,
        "replay_start": "2026-10-01T00:00:00+05:30", "replay_end": "2026-11-27T23:00:00+05:30"})
    assert r.status_code == 409 and "validation run" in r.json()["detail"]

    job2 = c.post("/api/v1/backtests/validation", headers=h(), json={
        "base": base, "validation": {"method": "rolling", "grid": {"STR-01": {"fast": [5, 9]}},
                                     "train_months": 2, "test_months": 1, "min_trades": 1,
                                     "warmup_bars": 200}}).json()["job_id"]
    Worker(c.factory).process_one()
    wf = c.get(f"/api/v1/backtests/{job2}", headers=h(VIEW)).json()["breakdown"]["validation"]
    assert wf["method"] == "rolling" and wf["folds"]
    for f in wf["folds"]:
        assert f["train"]["end"] < f["test"]["start"]


def test_trade_log_lists_trades_across_sessions(loaded):
    c = loaded
    r = c.post("/api/v1/backtests", headers=h(), json={"instrument": "NIFTY", "timeframe": "15m",
                                                       "per_source_breakdown": False})
    job = r.json()["job_id"]
    Worker(c.factory).process_one()
    sid = c.post("/api/v1/paper/sessions", headers=h(), json={
        "name": "log", "kind": "replay", "from_backtest": job,
        "replay_start": "2026-10-01T00:00:00+05:30", "replay_end": "2026-11-27T23:00:00+05:30"}).json()["id"]
    for _ in range(40):
        if not Worker(c.factory).process_one():
            break
    log = c.get("/api/v1/paper/trade-log", headers=h(VIEW)).json()
    assert log["summary"]["trades"] == len(log["trades"]) > 0
    t = log["trades"][0]
    assert t["session_id"] == sid and t["session_name"] == "log" and t["simulated"] is True
    closed = [x for x in log["trades"] if x["status"] == "CLOSED"]
    assert all(x["exit_reasons"] for x in closed)
    assert log["summary"]["realized_pnl"] == round(sum(x["realized_pnl"] for x in log["trades"]), 2)
    times = [x["entry_time"] for x in log["trades"]]
    assert times == sorted(times, reverse=True)
    only_live = c.get("/api/v1/paper/trade-log?kind=live", headers=h(VIEW)).json()
    assert only_live["trades"] == [] and only_live["summary"]["win_rate"] is None
    assert c.get("/api/v1/paper/trade-log?status=BAD", headers=h(VIEW)).status_code == 422
