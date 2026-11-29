"""Black-Scholes premium for European index options (NSE index options are European)."""
import math
from datetime import datetime

YEAR_SECONDS = 365.0 * 24 * 3600
MIN_T = 15 * 60 / YEAR_SECONDS  # never price with less than 15 minutes left


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def years_to(expiry: datetime, now: datetime) -> float:
    return max((expiry - now).total_seconds() / YEAR_SECONDS, MIN_T)


def bs_price(spot: float, strike: float, t: float, vol: float, kind: str,
             rate: float = 0.065) -> float:
    if vol <= 0 or t <= 0:
        return max(spot - strike, 0.0) if kind == "CE" else max(strike - spot, 0.0)
    sq = vol * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + 0.5 * vol * vol) * t) / sq
    d2 = d1 - sq
    disc = math.exp(-rate * t)
    if kind == "CE":
        return spot * _ncdf(d1) - strike * disc * _ncdf(d2)
    return strike * disc * _ncdf(-d2) - spot * _ncdf(-d1)
