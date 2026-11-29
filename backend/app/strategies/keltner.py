from app.strategies.base import BaseStrategy, cross_down, cross_up, frame


class KeltnerBreakout(BaseStrategy):
    id, name, family = "STR-14", "Keltner Breakout", "breakout"
    description = "Close breaking out of the Keltner Channel."
    entry_rules = "BUY on a cross above the upper channel; SELL below the lower."
    exit_rules = "Close back across the middle EMA."
    stop_logic = "Middle EMA."
    default_params = {"period": 20, "atr_period": 10, "multiplier": 2.0}

    def warmup_bars(self):
        return max(3 * self.params["period"], 5 * self.params["atr_period"])

    def compute(self, ctx):
        k = ctx.ind.get("keltner", **self.params)
        c = ctx.df.close
        return frame(cross_up(c, k.upper), cross_down(c, k.lower), c < k.middle, c > k.middle,
                     k.middle, k.middle, upper=k.upper, lower=k.lower, middle=k.middle)

    def explain(self, row, side):
        level = row.upper if side > 0 else row.lower
        return f"Close broke the {'upper' if side > 0 else 'lower'} Keltner line {level:.2f}"
