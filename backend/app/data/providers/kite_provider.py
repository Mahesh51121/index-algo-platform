"""Zerodha Kite Connect market data through the official SDK, locked to read-only use.

The guard sits at the SDK's single HTTP choke point: anything other than a GET, or the login
session POST/DELETE, raises before a request leaves the process.
"""
import threading
import time
from datetime import datetime, timedelta

import pandas as pd
from kiteconnect import KiteConnect
from kiteconnect import exceptions as kite_errors

from app.core.constants import IST
from app.core.enums import Instrument, Timeframe
from app.core.exceptions import ProviderAuthError, ProviderError, RealOrderBlockedError
from app.data.providers.base_provider import MarketDataProvider
from app.data.providers.instrument_registry import InstrumentRegistry

_ALLOWED_WRITES = {("api.token", "POST"), ("api.token.invalidate", "DELETE")}
_ALLOWED_READS = {"market.instruments", "market.instruments.all", "market.historical"}


class ReadOnlyKiteConnect(KiteConnect):
    def _request(self, route, method, *args, **kwargs):
        allowed = (route, method) in _ALLOWED_WRITES or (method == "GET" and
                                                         route in _ALLOWED_READS)
        if not allowed:
            raise RealOrderBlockedError(f"blocked Kite call: {method} {route}")
        return super()._request(route, method, *args, **kwargs)


KITE_INTERVAL = {Timeframe.M5: "5minute", Timeframe.M15: "15minute",
                 Timeframe.H1: "60minute", Timeframe.D1: "day"}
# Per-request day caps as stated by Kite staff (forum discussion 3105).
KITE_MAX_DAYS = {Timeframe.M5: 100, Timeframe.M15: 200, Timeframe.H1: 400, Timeframe.D1: 2000}


class RateLimiter:
    """Minimum spacing between calls. Historical endpoint limit: 3 requests/second."""

    def __init__(self, per_second: float = 3, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = 1 / per_second, clock, sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self.clock()
            if now < self._next:
                self.sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


def chunk_ranges(start: datetime, end: datetime, max_days: int):
    while start <= end:
        stop = min(start + timedelta(days=max_days) - timedelta(seconds=1), end)
        yield start, stop
        start = stop + timedelta(seconds=1)


class KiteProvider(MarketDataProvider):
    name = "kite"

    def __init__(self, client, registry: InstrumentRegistry, limiter: RateLimiter | None = None,
                 max_retries: int = 4, sleep=time.sleep):
        self.client, self.registry = client, registry
        self.limiter = limiter or RateLimiter()
        self.max_retries, self.sleep = max_retries, sleep
        self.last_error: str | None = None

    def _call(self, fn, *args):
        for attempt in range(self.max_retries):
            self.limiter.wait()
            try:
                return fn(*args)
            except (kite_errors.TokenException, kite_errors.PermissionException) as exc:
                self.last_error = type(exc).__name__
                raise ProviderAuthError("Kite session expired or not permitted") from None
            except kite_errors.InputException as exc:
                raise ProviderError(f"Kite rejected the request: {exc}") from None
            except (kite_errors.KiteException, OSError) as exc:
                self.last_error = type(exc).__name__
                retryable = (isinstance(exc, (kite_errors.NetworkException, OSError))
                             or getattr(exc, "code", None) == 429)
                if not retryable or attempt == self.max_retries - 1:
                    raise ProviderError(f"Kite request failed: {type(exc).__name__}") from None
                self.sleep(2 ** attempt)

    def load_instruments(self) -> dict:
        return self.registry.load_kite_dump(self._call(self.client.instruments, "NSE"))

    def get_historical(self, instrument: Instrument, timeframe: Timeframe,
                       start: datetime, end: datetime) -> pd.DataFrame:
        tf = Timeframe(timeframe)
        token = self.registry.token(Instrument(instrument))
        rows: dict = {}
        naive = lambda d: d.astimezone(IST).replace(tzinfo=None)  # API expects IST wall time
        for a, b in chunk_ranges(start, end, KITE_MAX_DAYS[tf]):
            for r in self._call(self.client.historical_data, token, naive(a), naive(b),
                                KITE_INTERVAL[tf]):
                volume = r.get("volume")
                rows[r["date"]] = {"timestamp": r["date"], "open": r["open"], "high": r["high"],
                                   "low": r["low"], "close": r["close"],
                                   # Index volume is reported as 0: store as unavailable.
                                   "volume": volume if volume else None}
        return pd.DataFrame([rows[k] for k in sorted(rows)],
                            columns=["timestamp", "open", "high", "low", "close", "volume"])

    def volume_semantics(self, instrument):
        return "none_index"

    def status(self):
        return {"provider": self.name, "last_error": self.last_error}


def make_ticker(api_key: str, access_token: str):
    """Kite's market-data WebSocket client (it has no order functions)."""
    from kiteconnect import KiteTicker
    return KiteTicker(api_key, access_token, reconnect=True, reconnect_max_tries=300)
