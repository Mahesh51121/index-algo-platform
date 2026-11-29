from app.strategies.base import BaseStrategy, cross_down, cross_up, frame, swing_high, swing_low


class RsiReversal(BaseStrategy):
    id, name, family = "STR-03", "RSI Reversal", "mean_reversion"
    description = "RSI leaving an extreme zone with a confirming candle."
    entry_rules = ("BUY: RSI crosses back above oversold and close > previous close. "
                   "SELL: RSI crosses back below overbought and close < previous close.")
    exit_rules = "Long exits at RSI >= exit_long; short exits at RSI <= exit_short."
    stop_logic = "Recent swing extreme."
    default_params = {"period": 14, "oversold": 30.0, "overbought": 70.0, "exit_long": 55.0,
                      "exit_short": 45.0, "swing_lookback": 10}

    def validate(self):
        if not 0 < self.params["oversold"] < self.params["overbought"] < 100:
            raise ValueError("need 0 < oversold < overbought < 100")

    def warmup_bars(self):
        return 5 * self.params["period"]

    def compute(self, ctx):
        p, c = self.params, ctx.df.close
        r = ctx.ind.get("rsi", period=p["period"])
        return frame(cross_up(r, p["oversold"]) & (c > c.shift(1)),
                     cross_down(r, p["overbought"]) & (c < c.shift(1)),
                     r >= p["exit_long"], r <= p["exit_short"],
                     swing_low(ctx.df, p["swing_lookback"]),
                     swing_high(ctx.df, p["swing_lookback"]), rsi=r)

    def explain(self, row, side):
        level = self.params["oversold" if side > 0 else "overbought"]
        return f"RSI {row.rsi:.1f} crossed back {'above' if side > 0 else 'below'} {level:g}"
