import numpy as np
import pandas as pd

from app.patterns.pivots import swing_pivots
from app.strategies.base import BaseStrategy, frame


class RsiDivergence(BaseStrategy):
    id, name, family = "STR-10", "RSI Divergence", "mean_reversion"
    description = "Regular divergence between confirmed price pivots and RSI."
    entry_rules = ("BUY: lower pivot low with higher RSI. SELL: higher pivot high with lower "
                   "RSI. Signals only on the bar that CONFIRMS the second pivot.")
    exit_rules = "RSI crossing the 55 (long) / 45 (short) level."
    stop_logic = "Second divergence pivot."
    default_params = {"period": 14, "left": 3, "right": 3, "min_separation": 5,
                      "max_separation": 60, "min_rsi_difference": 3.0, "zone_low": 45.0,
                      "zone_high": 55.0}

    def warmup_bars(self):
        return 5 * self.params["period"]

    def compute(self, ctx):
        p, df = self.params, ctx.df
        r = ctx.ind.get("rsi", period=p["period"])
        rv, n = r.to_numpy(), len(df)
        buy, sell = np.zeros(n, bool), np.zeros(n, bool)
        lstop, sstop = np.full(n, np.nan), np.full(n, np.nan)
        previous: dict = {}
        for pv in swing_pivots(df, p["left"], p["right"]):
            old, previous[pv.kind] = previous.get(pv.kind), pv
            if old is None or not p["min_separation"] <= pv.index - old.index <= p["max_separation"]:
                continue
            a, b, i = rv[old.index], rv[pv.index], pv.confirmed_index
            if np.isnan(a) or np.isnan(b):
                continue
            if (pv.kind == "L" and pv.price < old.price and b - a >= p["min_rsi_difference"]
                    and a <= p["zone_low"]):
                buy[i], lstop[i] = True, pv.price
            if (pv.kind == "H" and pv.price > old.price and a - b >= p["min_rsi_difference"]
                    and a >= p["zone_high"]):
                sell[i], sstop[i] = True, pv.price
        idx = df.index
        return frame(pd.Series(buy, idx), pd.Series(sell, idx), r >= 55, r <= 45,
                     pd.Series(lstop, idx), pd.Series(sstop, idx), rsi=r)

    def explain(self, row, side):
        kind = "Bullish" if side > 0 else "Bearish"
        return f"{kind} RSI divergence confirmed (RSI now {row.rsi:.1f})"
