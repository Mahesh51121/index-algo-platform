from app.strategies.base import BaseStrategy, cross_down, cross_up, frame


class IchimokuStrategy(BaseStrategy):
    id, name, family = "STR-13", "Ichimoku", "trend"
    description = "Tenkan/Kijun cross outside the cloud with causal Chikou confirmation."
    entry_rules = ("BUY: Tenkan crosses above Kijun, close above both cloud spans and above the "
                   "close 26 bars ago (Chikou condition). SELL: mirror.")
    exit_rules = "Close back across the Kijun line."
    stop_logic = "Far side of the Kijun / near cloud edge, whichever is nearer."
    default_params = {"tenkan": 9, "kijun": 26, "senkou_b": 52, "displacement": 26}

    def warmup_bars(self):
        return self.params["senkou_b"] + self.params["displacement"]

    def compute(self, ctx):
        ik = ctx.ind.get("ichimoku", **self.params)
        c = ctx.df.close
        top = ik[["span_a", "span_b"]].max(axis=1, skipna=False)
        bottom = ik[["span_a", "span_b"]].min(axis=1, skipna=False)
        long_stop = ik.kijun.where(ik.kijun < c, bottom)
        short_stop = ik.kijun.where(ik.kijun > c, top)
        return frame(cross_up(ik.tenkan, ik.kijun) & (c > top) & (c > ik.chikou_reference),
                     cross_down(ik.tenkan, ik.kijun) & (c < bottom) & (c < ik.chikou_reference),
                     c < ik.kijun, c > ik.kijun, long_stop, short_stop,
                     tenkan=ik.tenkan, kijun=ik.kijun, span_a=ik.span_a, span_b=ik.span_b)

    def explain(self, row, side):
        word = "above" if side > 0 else "below"
        return f"Tenkan crossed {word} Kijun with price {word} the cloud"
