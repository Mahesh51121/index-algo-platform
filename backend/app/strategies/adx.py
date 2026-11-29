from app.strategies.base import BaseStrategy, frame


class AdxPullback(BaseStrategy):
    id, name, family = "STR-09", "ADX Pullback", "trend"
    description = "Resumption after a pullback to the EMA inside a strong trend."
    entry_rules = ("BUY: ADX above threshold, +DI > -DI, a low touched the EMA within the "
                   "pullback window, and close crosses back above the previous high while above "
                   "the EMA. SELL: mirror.")
    exit_rules = "ADX below exit threshold or DI lines reverse."
    stop_logic = "Pullback extreme."
    default_params = {"adx_period": 14, "adx_threshold": 25.0, "adx_exit": 20.0, "ema": 21,
                      "pullback_window": 5}

    def warmup_bars(self):
        return max(8 * self.params["adx_period"], 3 * self.params["ema"])

    def compute(self, ctx):
        p, df = self.params, ctx.df
        a = ctx.ind.get("adx", period=p["adx_period"])
        e = ctx.ind.get("ema", period=p["ema"])
        n = p["pullback_window"]
        strong = a.adx > p["adx_threshold"]
        dipped = (df.low <= e).astype(float).rolling(n).max() == 1
        popped = (df.high >= e).astype(float).rolling(n).max() == 1
        resume_up = (df.close > df.high.shift(1)) & (df.close > e)
        resume_down = (df.close < df.low.shift(1)) & (df.close < e)
        weak = a.adx < p["adx_exit"]
        return frame(strong & (a.plus_di > a.minus_di) & dipped & resume_up,
                     strong & (a.minus_di > a.plus_di) & popped & resume_down,
                     weak | (a.minus_di > a.plus_di), weak | (a.plus_di > a.minus_di),
                     df.low.rolling(n).min(), df.high.rolling(n).max(),
                     adx=a.adx, plus_di=a.plus_di, minus_di=a.minus_di, ema=e)

    def explain(self, row, side):
        return (f"ADX {row.adx:.1f} trend; price resumed {'up' if side > 0 else 'down'} after "
                f"pulling back to EMA {row.ema:.2f}")
