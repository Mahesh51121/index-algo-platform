"""Strike and expiry selection for NIFTY / BANKNIFTY index options."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.core.constants import IST

STRIKE_STEP = {"NIFTY": 50, "BANKNIFTY": 100}
# Since 1 Sep 2025 NSE index derivatives expire on Tuesday: NIFTY weekly, BANKNIFTY monthly
# (last Tuesday). A holiday moves the expiry to the previous trading day.
EXPIRY_WEEKDAY = 1  # Tuesday
WEEKLY = {"NIFTY": True, "BANKNIFTY": False}
EXPIRY_CLOSE = time(15, 30)


@dataclass(frozen=True)
class OptionContract:
    underlying: str
    expiry: date
    strike: int
    kind: str  # "CE" or "PE"

    @property
    def symbol(self) -> str:
        """Readable name, e.g. NIFTY 25 Nov 2026 25300 CE (not a Kite tradingsymbol)."""
        return f"{self.underlying} {self.expiry:%d %b %Y} {self.strike} {self.kind}"

    def expiry_at(self) -> datetime:
        return datetime.combine(self.expiry, EXPIRY_CLOSE, IST)


def itm_strike(underlying: str, spot: float, kind: str, steps: int = 1,
               step: int | None = None) -> int:
    """`steps` strikes in the money from the ATM strike (nearest strike to spot)."""
    step = step or STRIKE_STEP[underlying]
    atm = int(round(spot / step) * step)
    return atm - steps * step if kind == "CE" else atm + steps * step


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _adjust(d: date, is_trading_day) -> date:
    while is_trading_day is not None and not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def expiry_for(underlying: str, on: date, is_trading_day=None, min_days: int = 1) -> date:
    """First expiry at least `min_days` calendar days after `on` (so a trade never opens on
    expiry day, when premiums decay fastest)."""
    if WEEKLY[underlying]:
        d = on + timedelta(days=(EXPIRY_WEEKDAY - on.weekday()) % 7)
        while True:
            e = _adjust(d, is_trading_day)
            if (e - on).days >= min_days:
                return e
            d += timedelta(days=7)
    y, mth = on.year, on.month
    while True:
        e = _adjust(_last_weekday_of_month(y, mth, EXPIRY_WEEKDAY), is_trading_day)
        if (e - on).days >= min_days:
            return e
        y, mth = (y + 1, 1) if mth == 12 else (y, mth + 1)


def choose_contract(underlying: str, spot: float, direction: int, when: datetime,
                    is_trading_day=None, itm_steps: int = 1, step: int | None = None
                    ) -> OptionContract:
    """Long signal -> buy a call; short signal -> buy a put."""
    kind = "CE" if direction > 0 else "PE"
    day = when.astimezone(IST).date()
    return OptionContract(underlying, expiry_for(underlying, day, is_trading_day),
                          itm_strike(underlying, spot, kind, itm_steps, step), kind)
