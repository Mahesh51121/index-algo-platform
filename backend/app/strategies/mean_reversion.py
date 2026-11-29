import numpy as np

from app.strategies.base import BaseStrategy, cross_down, cross_up, frame


class StatisticalMeanReversion(BaseStrategy):
    id, name, family = "STR-15", "Statistical Mean Reversion", "mean_reversion"
    description = "Z-score turning back from an extreme while the market is not trending."
    entry_rules = ("BUY: z-score crosses back above -entry_z with ADX below max_adx. "
                   "SELL: crosses back below +entry_z.")
    exit_rules = "Z-score returning to zero."
    stop_logic = "Signal close -/+ stop_atr x ATR."
    default_params = {"period": 20, "entry_z": 2.0, "max_adx": 25.0, "stop_atr": 2.0}

    def warmup_bars(self):
        return max(8 * 14, self.params["period"] + 1)

    def compute(self, ctx):
        p, c = self.params, ctx.df.close
        mean = c.rolling(p["period"]).mean()
        sd = c.rolling(p["period"]).std(ddof=0).replace(0, np.nan)
        z = (c - mean) / sd
        adx = ctx.ind.get("adx").adx
        atr = ctx.ind.get("atr")
        quiet = adx < p["max_adx"]
        return frame(cross_up(z, -p["entry_z"]) & quiet, cross_down(z, p["entry_z"]) & quiet,
                     z >= 0, z <= 0, c - p["stop_atr"] * atr, c + p["stop_atr"] * atr,
                     zscore=z, adx=adx, mean=mean)

    def explain(self, row, side):
        return (f"Z-score {row.zscore:.2f} reverting from an extreme; ADX {row.adx:.1f}; "
                f"mean {row['mean']:.2f}")
