from app.strategies.base import BaseStrategy, cross_down, cross_up, frame, swing_high, swing_low


class EmaCrossover(BaseStrategy):
    id, name, family = "STR-01", "EMA Crossover", "trend"
    description = "Fast EMA crossing slow EMA, filtered by a long trend EMA."
    entry_rules = "BUY: EMA fast crosses above slow with close above trend EMA. SELL: mirror."
    exit_rules = "Opposite fast/slow cross."
    stop_logic = "Lowest low / highest high of the last swing_lookback bars."
    default_params = {"fast": 9, "slow": 21, "trend": 50, "trend_filter": True,
                      "swing_lookback": 10}

    def validate(self):
        if self.params["fast"] >= self.params["slow"]:
            raise ValueError("fast must be shorter than slow")

    def warmup_bars(self):
        p = self.params
        return 3 * max(p["slow"], p["trend"] if p["trend_filter"] else 0)

    def compute(self, ctx):
        p, c = self.params, ctx.df.close
        fast, slow = ctx.ind.get("ema", period=p["fast"]), ctx.ind.get("ema", period=p["slow"])
        trend = ctx.ind.get("ema", period=p["trend"])
        up, down = cross_up(fast, slow), cross_down(fast, slow)
        keep_l = (c > trend) if p["trend_filter"] else True
        keep_s = (c < trend) if p["trend_filter"] else True
        return frame(up & keep_l, down & keep_s, down, up,
                     swing_low(ctx.df, p["swing_lookback"]),
                     swing_high(ctx.df, p["swing_lookback"]),
                     ema_fast=fast, ema_slow=slow, ema_trend=trend)

    def explain(self, row, side):
        word = "above" if side > 0 else "below"
        return (f"EMA{self.params['fast']} {row.ema_fast:.2f} crossed {word} "
                f"EMA{self.params['slow']} {row.ema_slow:.2f}")
