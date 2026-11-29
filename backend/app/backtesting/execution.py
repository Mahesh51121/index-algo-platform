"""Fill rules for OHLC bars. The order of prices INSIDE a bar is unknown; every rule below is
the conservative choice unless lower-timeframe bars are supplied to resolve it."""
from dataclasses import dataclass

from app.backtesting.costs import CostConfig, slip


@dataclass(frozen=True)
class Bar:
    open: float
    high: float
    low: float
    close: float


def market_fill(price: float, side: int, cfg: CostConfig) -> float:
    return slip(price, side, cfg)


def stop_exit(direction: int, stop: float, bar: Bar, cfg: CostConfig) -> tuple[float, str] | None:
    """A LONG stop sells; gap through the stop fills at the (worse) open."""
    if direction > 0:
        if bar.open <= stop:
            return slip(bar.open, -1, cfg), "stop_gap"
        if bar.low <= stop:
            return slip(stop, -1, cfg), "stop"
    else:
        if bar.open >= stop:
            return slip(bar.open, 1, cfg), "stop_gap"
        if bar.high >= stop:
            return slip(stop, 1, cfg), "stop"
    return None


def target_hit(direction: int, target: float, bar: Bar) -> tuple[float, str] | None:
    """Resting limit: fills at the target. A gap beyond it is still credited only at the target
    (conservative: no price improvement assumed)."""
    if direction > 0 and bar.high >= target:
        return target, "target_gap" if bar.open >= target else "target"
    if direction < 0 and bar.low <= target:
        return target, "target_gap" if bar.open <= target else "target"
    return None
