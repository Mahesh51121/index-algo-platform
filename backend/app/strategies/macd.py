from app.strategies.base import BaseStrategy, cross_down, cross_up, frame, swing_high, swing_low


class MacdMomentum(BaseStrategy):
    id, name, family = "STR-08", "MACD Momentum", "trend"
    description = "MACD signal-line cross in the direction of the trend EMA."
    entry_rules = ("BUY: MACD crosses above signal, histogram rising, close above trend EMA. "
                   "SELL: mirror.")
    exit_rules = "Opposite MACD/signal cross."
    stop_logic = "Recent swing extreme."
    default_params = {"fast": 12, "slow": 26, "signal": 9, "trend": 50, "swing_lookback": 10}

    def validate(self):
        if self.params["fast"] >= self.params["slow"]:
            raise ValueError("fast must be shorter than slow")

    def warmup_bars(self):
        return max(3 * self.params["slow"] + self.params["signal"], 3 * self.params["trend"])

    def compute(self, ctx):
        p, c = self.params, ctx.df.close
        m = ctx.ind.get("macd", fast=p["fast"], slow=p["slow"], signal=p["signal"])
        trend = ctx.ind.get("ema", period=p["trend"])
        up, down = cross_up(m.macd, m.signal), cross_down(m.macd, m.signal)
        rising = m.histogram > m.histogram.shift(1)
        falling = m.histogram < m.histogram.shift(1)
        return frame(up & rising & (c > trend), down & falling & (c < trend), down, up,
                     swing_low(ctx.df, p["swing_lookback"]),
                     swing_high(ctx.df, p["swing_lookback"]),
                     macd=m.macd, macd_signal=m.signal, histogram=m.histogram)

    def explain(self, row, side):
        return (f"MACD {row.macd:.2f} crossed {'above' if side > 0 else 'below'} signal "
                f"{row.macd_signal:.2f} with the trend")
