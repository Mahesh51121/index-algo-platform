"""Signal quality: how well a setup matches the configured rules (0..100).

It is NOT a probability of profit and must never be presented as one.
"""
import numpy as np
import pandas as pd

WEIGHTS = {"agreement": 0.35, "breadth": 0.25, "regime": 0.15, "pattern": 0.15, "volume": 0.10}


def score(lead_n, opp_n, mixed_n, regime_align, pattern_quality, volume_ok) -> np.ndarray:
    """All inputs are arrays; pattern_quality/volume_ok may be NaN when not measurable."""
    total = lead_n + opp_n + mixed_n
    parts = {
        "agreement": np.where(total > 0, lead_n / np.maximum(total, 1), 0.0),
        "breadth": np.minimum(1.0, lead_n / 4.0),
        "regime": regime_align,
        "pattern": pattern_quality,
        "volume": volume_ok,
    }
    num = np.zeros(len(lead_n))
    den = np.zeros(len(lead_n))
    for k, v in parts.items():
        v = np.asarray(v, float)
        ok = np.isfinite(v)
        num += np.where(ok, WEIGHTS[k] * v, 0.0)
        den += np.where(ok, WEIGHTS[k], 0.0)
    return np.round(100 * num / np.maximum(den, 1e-12), 1)


def as_frame(values: np.ndarray, index) -> pd.Series:
    return pd.Series(values, index=index, name="quality")
