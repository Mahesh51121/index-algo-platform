"""Platform instruments and their provider mapping. Tokens come from the provider's instrument
dump at runtime and are never hardcoded."""
from dataclasses import dataclass

from app.core.enums import Instrument
from app.core.exceptions import ProviderError


@dataclass(frozen=True)
class InstrumentDef:
    symbol: Instrument
    name: str
    exchange: str
    kite_tradingsymbol: str
    kite_segment: str = "INDICES"


INSTRUMENTS = {
    Instrument.NIFTY: InstrumentDef(Instrument.NIFTY, "NIFTY 50", "NSE", "NIFTY 50"),
    Instrument.BANKNIFTY: InstrumentDef(Instrument.BANKNIFTY, "NIFTY Bank", "NSE", "NIFTY BANK"),
}


class InstrumentRegistry:
    def __init__(self):
        self._tokens: dict[Instrument, int] = {}

    def load_kite_dump(self, rows: list[dict]) -> dict[Instrument, int]:
        found: dict[Instrument, int] = {}
        for sym, d in INSTRUMENTS.items():
            matches = [r for r in rows if r.get("tradingsymbol") == d.kite_tradingsymbol
                       and r.get("segment") == d.kite_segment and r.get("exchange") == d.exchange]
            if len(matches) != 1:
                raise ProviderError(f"expected exactly one {d.kite_tradingsymbol} index in the "
                                    f"instrument dump, found {len(matches)}")
            found[sym] = int(matches[0]["instrument_token"])
        self._tokens = found
        return found

    def token(self, instrument: Instrument) -> int:
        if instrument not in self._tokens:
            raise ProviderError("instrument tokens not loaded")
        return self._tokens[instrument]

    def by_token(self, token: int) -> Instrument | None:
        return next((k for k, v in self._tokens.items() if v == token), None)
