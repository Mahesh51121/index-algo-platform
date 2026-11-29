"""Central indicator registry with per-frame caching."""
from dataclasses import dataclass
from typing import Callable

import pandas as pd

from app.indicators import momentum, trend, volatility, volume


@dataclass(frozen=True)
class IndicatorSpec:
    name: str
    func: Callable[..., pd.Series | pd.DataFrame]
    defaults: dict
    warmup: Callable[[dict], int]  # bars until values are usable and seed effects have decayed


def _col(fn):
    return lambda df, **p: fn(df.close, **p)


_BASE = {
    "ema": IndicatorSpec("ema", _col(trend.ema), {"period": 21}, lambda p: 3 * p["period"]),
    "sma": IndicatorSpec("sma", _col(trend.sma), {"period": 20}, lambda p: p["period"]),
    "rsi": IndicatorSpec("rsi", _col(momentum.rsi), {"period": 14}, lambda p: 5 * p["period"]),
    "macd": IndicatorSpec("macd", _col(momentum.macd), {"fast": 12, "slow": 26, "signal": 9},
                          lambda p: 3 * p["slow"] + p["signal"]),
    "atr": IndicatorSpec("atr", volatility.atr, {"period": 14}, lambda p: 5 * p["period"]),
    "adx": IndicatorSpec("adx", trend.adx, {"period": 14}, lambda p: 8 * p["period"]),
    "supertrend": IndicatorSpec("supertrend", trend.supertrend,
                                {"period": 10, "multiplier": 3.0}, lambda p: 8 * p["period"]),
    "bollinger": IndicatorSpec("bollinger", _col(volatility.bollinger),
                               {"period": 20, "std": 2.0}, lambda p: p["period"] + 1),
    "vwap": IndicatorSpec("vwap", volume.vwap, {"fallback": "none"}, lambda p: 1),
    "donchian": IndicatorSpec("donchian", volatility.donchian, {"period": 20},
                              lambda p: p["period"] + 1),
    "keltner": IndicatorSpec("keltner", volatility.keltner,
                             {"period": 20, "atr_period": 10, "multiplier": 2.0},
                             lambda p: max(3 * p["period"], 5 * p["atr_period"])),
    "ichimoku": IndicatorSpec("ichimoku", trend.ichimoku,
                              {"tenkan": 9, "kijun": 26, "senkou_b": 52, "displacement": 26},
                              lambda p: p["senkou_b"] + p["displacement"]),
    "pivot_points": IndicatorSpec("pivot_points", trend.pivot_points, {"period": "day"},
                                  lambda p: 1),
    "volume_sma": IndicatorSpec("volume_sma", volume.volume_sma, {"period": 20},
                                lambda p: p["period"]),
}

# The 19 indicators named in the specification.
REQUIRED = {
    "EMA_9": ("ema", {"period": 9}), "EMA_21": ("ema", {"period": 21}),
    "EMA_50": ("ema", {"period": 50}), "EMA_200": ("ema", {"period": 200}),
    "SMA_20": ("sma", {"period": 20}), "SMA_50": ("sma", {"period": 50}),
    "SMA_200": ("sma", {"period": 200}), "RSI_14": ("rsi", {}), "MACD_12_26_9": ("macd", {}),
    "ATR_14": ("atr", {}), "ADX_14": ("adx", {}), "SUPERTREND": ("supertrend", {}),
    "BOLLINGER": ("bollinger", {}), "VWAP": ("vwap", {}), "DONCHIAN": ("donchian", {}),
    "KELTNER": ("keltner", {}), "ICHIMOKU": ("ichimoku", {}),
    "PIVOT_POINTS": ("pivot_points", {}), "VOLUME_SMA": ("volume_sma", {}),
}


def resolve(name: str, **params) -> tuple[IndicatorSpec, dict]:
    if name in REQUIRED:
        base, preset = REQUIRED[name]
        params = {**preset, **params}
    else:
        base = name
    if base not in _BASE:
        raise KeyError(f"unknown indicator {name}")
    spec = _BASE[base]
    unknown = set(params) - set(spec.defaults)
    if unknown:
        raise ValueError(f"{base}: unknown parameters {sorted(unknown)}")
    merged = {**spec.defaults, **params}
    for key, value in merged.items():
        if isinstance(spec.defaults[key], (int, float)) and not (
                isinstance(value, (int, float)) and value > 0):
            raise ValueError(f"{base}.{key} must be a positive number")
        if isinstance(spec.defaults[key], int) and not isinstance(value, int):
            raise ValueError(f"{base}.{key} must be an integer")
    return spec, merged


def warmup_bars(name: str, **params) -> int:
    spec, merged = resolve(name, **params)
    return spec.warmup(merged)


class IndicatorCache:
    """Computes each (indicator, params) once per candle frame."""

    def __init__(self, df: pd.DataFrame):
        self.df = df
        self._cache: dict = {}

    def get(self, name: str, **params):
        spec, merged = resolve(name, **params)
        key = (spec.name, tuple(sorted(merged.items())))
        if key not in self._cache:
            self._cache[key] = spec.func(self.df, **merged)
        return self._cache[key]
