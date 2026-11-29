"""Breakout, invalidation, expiry and quality scoring on completed candles."""
import numpy as np

from app.core.enums import Direction
from app.patterns.base import Geometry, Market, PatternConfig


def breakout_direction(m: Market, t: int, g: Geometry, cfg: PatternConfig) -> Direction | None:
    buffer = cfg.breakout_buffer_atr * m.atr[t]
    if g.up_trigger and m.c[t] > g.up_trigger.at(t) + buffer:
        return Direction.LONG
    if g.down_trigger and m.c[t] < g.down_trigger.at(t) - buffer:
        return Direction.SHORT
    return None


def invalidated(m: Market, t: int, g: Geometry) -> bool:
    return bool((g.invalid_above and m.c[t] > g.invalid_above.at(t)) or
                (g.invalid_below and m.c[t] < g.invalid_below.at(t)))


def invalidation_price(g: Geometry, t: int, direction: Direction) -> float:
    if direction is Direction.LONG:
        line = g.invalid_below or g.down_trigger
    elif direction is Direction.SHORT:
        line = g.invalid_above or g.up_trigger
    else:
        line = g.invalid_below or g.down_trigger or g.invalid_above or g.up_trigger
    return float(line.at(t)) if line else float(g.boundary_low)


def volume_check(m: Market, t: int, cfg: PatternConfig) -> dict:
    average = m.vol_avg[t - 1] if t else np.nan
    if not (np.isfinite(average) and np.isfinite(m.v[t]) and m.v[t] > 0):
        return {"status": "unavailable"}
    ratio = float(m.v[t] / average)
    return {"status": "confirmed" if ratio >= cfg.volume_confirm_multiple else "not_confirmed",
            "ratio": round(ratio, 2)}


def quality(components: dict, cfg: PatternConfig) -> float:
    """0..100 weighted average of the components that could be measured. NOT a probability."""
    weights = {k: getattr(cfg, f"weight_{k}") for k in components}
    total = sum(weights.values())
    if total == 0:
        return 0.0
    return round(100 * sum(weights[k] * min(max(v, 0.0), 1.0)
                           for k, v in components.items()) / total, 1)
