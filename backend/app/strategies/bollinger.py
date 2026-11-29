from app.strategies.base import BaseStrategy, cross_down, cross_up, frame


class BollingerBreakout(BaseStrategy):
    id, name, family = "STR-04", "Bollinger Breakout", "breakout"
    description = "Close breaking out of the Bollinger Band while bandwidth expands."
    entry_rules = "BUY: close crosses above upper band and bandwidth rises. SELL: mirror."
    exit_rules = "Close back across the middle band."
    stop_logic = "Middle band."
    default_params = {"period": 20, "std": 2.0, "require_expansion": True}

    def warmup_bars(self):
        return self.params["period"] + 1

    def compute(self, ctx):
        p, c = self.params, ctx.df.close
        bb = ctx.ind.get("bollinger", period=p["period"], std=p["std"])
        wide = (bb.bandwidth > bb.bandwidth.shift(1)) if p["require_expansion"] else True
        return frame(cross_up(c, bb.upper) & wide, cross_down(c, bb.lower) & wide,
                     c < bb.middle, c > bb.middle, bb.middle, bb.middle,
                     upper=bb.upper, lower=bb.lower, bandwidth=bb.bandwidth)

    def explain(self, row, side):
        band = row.upper if side > 0 else row.lower
        return (f"Close broke the {'upper' if side > 0 else 'lower'} band at {band:.2f} with "
                f"bandwidth {row.bandwidth:.4f}")
