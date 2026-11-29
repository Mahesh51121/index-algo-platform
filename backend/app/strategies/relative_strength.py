from app.strategies.base import BaseStrategy, cross_down, cross_up, frame, swing_high, swing_low


class RelativeStrength(BaseStrategy):
    id, name, family = "STR-16", "Relative Strength", "relative_strength"
    description = "Momentum of the price ratio against the other index."
    entry_rules = ("BUY: ratio momentum over `lookback` crosses above +threshold while price is "
                   "above its trend EMA. SELL: mirror. Only identical timestamps are compared.")
    exit_rules = "Ratio momentum crossing zero."
    stop_logic = "Recent swing extreme."
    default_params = {"lookback": 20, "threshold": 0.005, "trend": 50, "swing_lookback": 10}
    requires_benchmark = True

    def warmup_bars(self):
        return max(3 * self.params["trend"], self.params["lookback"] + 2)

    def compute(self, ctx):
        p, c = self.params, ctx.df.close
        bench = ctx.benchmark.close.reindex(ctx.df.index)  # exact match only, no filling
        ratio = c / bench
        momentum = ratio / ratio.shift(p["lookback"]) - 1
        trend = ctx.ind.get("ema", period=p["trend"])
        return frame(cross_up(momentum, p["threshold"]) & (c > trend),
                     cross_down(momentum, -p["threshold"]) & (c < trend),
                     momentum < 0, momentum > 0, swing_low(ctx.df, p["swing_lookback"]),
                     swing_high(ctx.df, p["swing_lookback"]),
                     ratio=ratio, ratio_momentum=momentum)

    def explain(self, row, side):
        return (f"{'Out' if side > 0 else 'Under'}performing the benchmark: ratio momentum "
                f"{row.ratio_momentum:+.2%}")
