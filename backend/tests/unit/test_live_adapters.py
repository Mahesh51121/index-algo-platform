"""Candle builder and Kite adapter against FAKES. The live Kite service is not exercised."""
from datetime import datetime, timedelta, timezone

import pytest
from kiteconnect import exceptions as kite_errors

from app.core.constants import IST
from app.core.exceptions import ProviderAuthError, ProviderError
from app.data.candle_builder import CandleBuilder, Tick
from app.data.providers.authentication import KiteAuthManager
from app.data.providers.instrument_registry import InstrumentRegistry
from app.data.providers.kite_provider import KiteProvider, RateLimiter, chunk_ranges
from app.data.providers.market_stream import KiteMarketStream

T0 = datetime(2026, 3, 2, 9, 15, tzinfo=IST)
DUMP = [{"tradingsymbol": s, "segment": "INDICES", "exchange": "NSE", "instrument_token": t}
        for s, t in (("NIFTY 50", 111), ("NIFTY BANK", 222))]


def builder(calendar, tf="5m"):
    b = CandleBuilder("NIFTY", tf, calendar)
    b.on_connect(T0 - timedelta(minutes=1))
    return b


def feed(b, seconds, price_fn=lambda s: 100 + s / 100):
    out = []
    for s in seconds:
        out += b.on_tick(Tick("NIFTY", price_fn(s), T0 + timedelta(seconds=s)))
    return out


def test_candle_completes_only_on_next_bucket_or_clock(calendar):
    b = builder(calendar)
    assert feed(b, range(0, 300, 10)) == []        # mandatory 4/6: forming bar never emitted
    assert b.flush(T0 + timedelta(seconds=299)) == []
    (c,) = feed(b, [300])
    assert (c.open, c.close, c.is_complete) == (100.0, 102.9, True)
    assert c.volume is None


def test_duplicates_late_ticks_and_reconnect(calendar):
    """Mandatory test 7: replayed ticks cannot re-emit or alter a completed candle."""
    b = builder(calendar)
    first = feed(b, range(0, 301, 10))
    b.on_disconnect(T0 + timedelta(seconds=310))
    b.on_connect(T0 + timedelta(seconds=320))
    again = feed(b, range(0, 301, 10))
    assert len(first) == 1 and again == []
    assert b.stats["duplicate"] == 31
    assert feed(b, [15.5]) == [] and b.stats["late"] == 1
    (c,) = b.flush(T0 + timedelta(seconds=603))
    assert not c.is_complete                        # disconnected during the bar


def test_gaps_flagged_never_synthesised(calendar):
    b = builder(calendar)
    out = feed(b, list(range(0, 300, 10)) + [900, 910]) + b.flush(T0 + timedelta(minutes=25))
    assert [c.timestamp for c in out] == [T0, T0 + timedelta(minutes=15)]
    assert b.gaps[0]["count"] == 2
    late_start = CandleBuilder("NIFTY", "5m", calendar)
    late_start.on_connect(T0 + timedelta(seconds=200))
    feed(late_start, [200])
    assert not late_start.flush(T0 + timedelta(minutes=6))[0].is_complete


class Ticker:
    MODE_FULL = "full"

    def __init__(self):
        self.subscribed = self.mode = None

    def connect(self, threaded):
        self.on_connect(self, {})

    def close(self):
        pass

    def subscribe(self, tokens):
        self.subscribed = tokens

    def set_mode(self, mode, tokens):
        self.mode = mode


def test_stream_to_candle_builder(calendar):
    reg = InstrumentRegistry()
    reg.load_kite_dump(DUMP)
    clock = {"now": T0.astimezone(timezone.utc) - timedelta(seconds=5)}
    got, ticker = [], Ticker()
    stream = KiteMarketStream(ticker, reg, [CandleBuilder("NIFTY", "5m", calendar)], got.append,
                              clock=lambda: clock["now"])
    stream.start()
    assert ticker.subscribed == [111] and ticker.mode == "full" and stream.state == "connected"
    for s in range(0, 301, 5):
        clock["now"] = (T0 + timedelta(seconds=s)).astimezone(timezone.utc)
        naive_local = (T0 + timedelta(seconds=s)).astimezone().replace(tzinfo=None)  # SDK form
        ticker.on_ticks(ticker, [{"instrument_token": 111, "last_price": 100.0 + s,
                                  "exchange_timestamp": naive_local},
                                 {"instrument_token": 999, "last_price": 1}])
    assert len(got) == 1 and got[0].is_complete and got[0].timestamp == T0
    assert stream.rejected_ticks == 61 and not stream.freshness()["NIFTY"]["stale"]
    clock["now"] += timedelta(minutes=2)
    assert stream.freshness()["NIFTY"]["stale"]
    stream.stop()
    assert stream.state == "disconnected"


def test_registry_requires_exact_match():
    with pytest.raises(ProviderError):
        InstrumentRegistry().load_kite_dump(DUMP[:1])


class Client:
    def __init__(self, fail=()):
        self.calls, self.fail = [], list(fail)

    def historical_data(self, token, a, b, interval):
        self.calls.append((token, a, b, interval))
        if self.fail:
            raise self.fail.pop(0)
        return [{"date": a.replace(tzinfo=IST), "open": 1, "high": 2, "low": 1, "close": 2,
                 "volume": 0}]


def provider(client):
    reg = InstrumentRegistry()
    reg.load_kite_dump(DUMP)
    return KiteProvider(client, reg, RateLimiter(1000), sleep=lambda s: None)


def test_historical_is_chunked_and_index_volume_is_unavailable():
    client = Client()
    df = provider(client).get_historical("NIFTY", "5m", T0, T0 + timedelta(days=250))
    assert len(client.calls) == 3 and client.calls[0][3] == "5minute"
    assert all((b - a).days <= 100 for _, a, b, _ in client.calls)
    assert df["volume"].isna().all()


def test_chunks_cover_range_without_overlap():
    parts = list(chunk_ranges(T0, T0 + timedelta(days=450), 200))
    assert parts[0][0] == T0 and parts[-1][1] == T0 + timedelta(days=450)
    assert all(parts[i + 1][0] - parts[i][1] == timedelta(seconds=1) for i in range(2))


def test_retry_rate_limit_and_session_expiry():
    c = Client([kite_errors.NetworkException("x"), kite_errors.GeneralException("rl", code=429)])
    assert len(provider(c).get_historical("NIFTY", "5m", T0, T0)) == 1 and len(c.calls) == 3
    with pytest.raises(ProviderAuthError):
        provider(Client([kite_errors.TokenException("expired")])).get_historical(
            "NIFTY", "5m", T0, T0)
    bad = Client([kite_errors.InputException("bad")])
    with pytest.raises(ProviderError):
        provider(bad).get_historical("NIFTY", "5m", T0, T0)
    assert len(bad.calls) == 1


def test_rate_limiter_spacing():
    now, slept = [0.0], []
    limiter = RateLimiter(3, clock=lambda: now[0], sleep=slept.append)
    for _ in range(3):
        limiter.wait()
    assert slept == pytest.approx([1 / 3, 2 / 3])


def test_auth_never_exposes_tokens():
    class Auth:
        def set_session_expiry_hook(self, hook):
            self.hook = hook

        def set_access_token(self, token):
            pass

        def generate_session(self, rt, api_secret):
            if rt == "bad":
                raise RuntimeError(f"echo {api_secret}")
            return {"access_token": "TOPSECRET"}

        def login_url(self):
            return "https://kite.zerodha.com/connect/login?api_key=pub"

    from pydantic import SecretStr
    client = Auth()
    auth = KiteAuthManager(client, SecretStr("APISECRET"))
    with pytest.raises(ProviderAuthError) as err:
        auth.complete_login("bad")
    assert "APISECRET" not in str(err.value) and err.value.__cause__ is None
    auth.complete_login("good")
    assert auth.authenticated and "TOPSECRET" not in str(auth.status()) + repr(auth.__dict__)
    client.hook()
    assert not auth.authenticated
    with pytest.raises(ProviderAuthError):
        auth.require_token()


def test_gaps_spanning_a_session_boundary_are_recorded(calendar):
    b = builder(calendar, "15m")
    feed(b, [0, 60])                                   # 09:15 bar on 2 Mar
    nxt = T0 + timedelta(days=2)                       # 4 Mar 09:15 (3 Mar is Holi)
    b.on_tick(Tick("NIFTY", 101.0, nxt))
    assert b.gaps and b.gaps[0]["count"] == 24        # rest of 2 Mar
