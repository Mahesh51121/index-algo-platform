"""Causal swing-point detection.

A pivot at bar p needs `right` later bars to confirm it, so it only EXISTS from
confirmed_index = p + right. Consumers must not look at it earlier.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Pivot:
    index: int
    price: float
    kind: str  # "H" or "L"
    confirmed_index: int


def swing_pivots(df: pd.DataFrame, left: int = 3, right: int = 3) -> list[Pivot]:
    """All pivots in order of confirmation. Ties resolve to the earliest bar."""
    if left < 1 or right < 1:
        raise ValueError("left and right must be >= 1")
    high, low = df.high.to_numpy(), df.low.to_numpy()
    out: list[Pivot] = []
    for p in range(left, len(df) - right):
        if high[p] > np.max(high[p - left:p]) and high[p] >= np.max(high[p + 1:p + right + 1]):
            out.append(Pivot(p, float(high[p]), "H", p + right))
        if low[p] < np.min(low[p - left:p]) and low[p] <= np.min(low[p + 1:p + right + 1]):
            out.append(Pivot(p, float(low[p]), "L", p + right))
    return out


class ZigZag:
    """Alternating H/L sequence built strictly in confirmation order, so its state at bar t
    never depends on anything confirmed after t."""

    def __init__(self):
        self.pivots: list[Pivot] = []

    def add(self, batch: list[Pivot]) -> bool:
        """Add the pivots confirmed on one bar. Returns True if the sequence changed."""
        if len(batch) == 2 and self.pivots and batch[0].kind == self.pivots[-1].kind:
            batch = batch[::-1]
        changed = False
        for pv in batch:
            last = self.pivots[-1] if self.pivots else None
            if last is None or last.kind != pv.kind:
                if last and pv.index <= last.index:
                    continue
                self.pivots.append(pv)
                changed = True
            elif (pv.price > last.price) if pv.kind == "H" else (pv.price < last.price):
                self.pivots[-1] = pv
                changed = True
        return changed
