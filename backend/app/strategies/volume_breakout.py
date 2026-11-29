from app.strategies.base import BaseStrategy, frame


class VolumeBreakout(BaseStrategy):
    id, name, family = "STR-12", "Volume Breakout", "breakout"
    description = "Range breakout backed by unusual volume."
    entry_rules = ("BUY: close above the prior N-bar high with volume >= multiple x prior "
                   "average volume. SELL: mirror.")
    exit_rules = "Close back through the prior range midpoint."
    stop_logic = "Broken range boundary."
    default_params = {"period": 20, "volume_multiple": 1.5}
    requires_volume = True

    def warmup_bars(self):
        return self.params["period"] + 2

    def compute(self, ctx):
        p, df = self.params, ctx.df
        ch = ctx.ind.get("donchian", period=p["period"]).shift(1)
        avg = ctx.ind.get("volume_sma", period=p["period"]).shift(1)
        ratio = df.volume / avg
        surge = ratio >= p["volume_multiple"]
        return frame((df.close > ch.upper) & surge, (df.close < ch.lower) & surge,
                     df.close < ch.middle, df.close > ch.middle, ch.upper.where(df.close > ch.upper),
                     ch.lower.where(df.close < ch.lower),
                     range_high=ch.upper, range_low=ch.lower, volume_ratio=ratio)

    def explain(self, row, side):
        return (f"Range {'high' if side > 0 else 'low'} broken on {row.volume_ratio:.1f}x "
                f"average volume")
