import ast
import pathlib
from datetime import datetime

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.core.exceptions import RealOrderBlockedError
from app.core.logging import redact
from app.core.models import Candle
from app.data.providers.base_provider import MarketDataProvider
from app.data.providers.kite_provider import ReadOnlyKiteConnect

APP = pathlib.Path(__file__).parents[2] / "app"


def cfg(**kw):
    return Settings(_env_file=None, **kw)


def test_defaults_are_safe():
    s = cfg()
    assert s.app_mode == "TEST" and not s.broker_order_execution_enabled
    assert s.minimum_trading_sessions == 14


@pytest.mark.parametrize("kw", [
    {"broker_order_execution_enabled": True},
    {"minimum_trading_sessions": 13},
    {"app_mode": "TEST", "live_market_data_enabled": True},
    {"app_mode": "LIVE"},
    {"kite_data_provider_enabled": True},
    {"risk_engine_enabled": False},
    {"strategy_engine_enabled": False},
])
def test_incompatible_configuration_rejected(kw):
    with pytest.raises(ValidationError):
        cfg(**kw)


def test_public_config_has_no_secrets():
    s = cfg(kite_api_key="KEY123", kite_api_secret="SECRET123", api_operator_token="OP123",
            database_url="postgresql://u:DBPASS9@h/db")
    text = str(s.public_dict()) + repr(s) + str(s)
    assert not any(x in text for x in ("KEY123", "SECRET123", "OP123", "DBPASS9"))
    assert "database_url" not in s.public_dict()


@pytest.mark.parametrize("method", ["place_order", "modify_order", "cancel_order", "place_gtt",
                                    "place_mf_order", "convert_position", "exit_order"])
def test_real_order_calls_are_blocked_before_the_network(method, monkeypatch):
    """Mandatory test 15. Any HTTP attempt would raise a different error than the guard's."""
    client = ReadOnlyKiteConnect(api_key="x", access_token="y")
    monkeypatch.setattr(client.reqsession, "request",
                        lambda *a, **k: pytest.fail("request left the process"))
    args = {"place_order": dict(variety="regular", exchange="NSE", tradingsymbol="A",
                                transaction_type="BUY", quantity=1, product="MIS",
                                order_type="MARKET"),
            "modify_order": dict(variety="regular", order_id="1"),
            "cancel_order": dict(variety="regular", order_id="1"),
            "exit_order": dict(variety="regular", order_id="1"),
            "place_gtt": dict(trigger_type="single", tradingsymbol="A", exchange="NSE",
                              trigger_values=[1], last_price=1,
                              orders=[{"transaction_type": "BUY", "quantity": 1,
                                       "order_type": "LIMIT", "product": "CNC", "price": 1}]),
            "place_mf_order": dict(tradingsymbol="A", transaction_type="BUY"),
            "convert_position": dict(exchange="NSE", tradingsymbol="A", transaction_type="BUY",
                                     position_type="day", quantity=1, old_product="MIS",
                                     new_product="CNC")}[method]
    with pytest.raises(RealOrderBlockedError):
        getattr(client, method)(**args)


def test_source_never_calls_order_functions():
    banned = {"place_order", "modify_order", "cancel_order", "exit_order", "place_gtt",
              "modify_gtt", "delete_gtt", "place_mf_order", "convert_position",
              "place_autoslice_order"}
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute):
                assert node.attr not in banned, f"{path}: {node.attr}"
            if isinstance(node, ast.ImportFrom) and node.module == "kiteconnect":
                assert path.name in {"kite_provider.py", "services.py"}, path
    assert not any(n in dir(MarketDataProvider) for n in banned)


def test_redaction():
    out = redact({"access_token": "abc", "nested": {"api_secret": "def"},
                  "url": "wss://x?api_key=KK&access_token=TT", "instrument_token": 256265})
    assert "abc" not in str(out) and "def" not in str(out)
    assert "KK" not in str(out) and "TT" not in str(out)
    assert out["instrument_token"] == 256265


@pytest.mark.parametrize("bad", [dict(high=99), dict(low=101), dict(close=float("nan")),
                                 dict(open=0), dict(timestamp=datetime(2026, 3, 2, 9, 15))])
def test_candle_model_validation(bad):
    base = dict(instrument="NIFTY", timeframe="5m", open=100, high=102, low=98, close=101,
                source="t", timestamp="2026-03-02T09:15:00+05:30")
    Candle(**base)
    with pytest.raises(ValidationError):
        Candle(**{**base, **bad})
