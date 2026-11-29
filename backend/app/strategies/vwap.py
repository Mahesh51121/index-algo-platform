from app.core.enums import Timeframe
from app.strategies.base import BaseStrategy, frame


class VwapReclaim(BaseStrategy):
    id, name, family = "STR-06", "VWAP Reclaim", "vwap"
    description = "Price reclaiming session VWAP after holding on the other side."
    entry_rules = ("BUY: close above VWAP after at least bars_on_other_side closes below it in "
                   "the same session. SELL: mirror.")
    exit_rules = "Close back across VWAP."
    stop_logic = "Extreme of the excursion plus the signal bar."
    default_params = {"bars_on_other_side": 3}
    timeframes = (Timeframe.M5, Timeframe.M15)
    requires_volume = True

    def warmup_bars(self):
        return self.params["bars_on_other_side"] + 1

    def compute(self, ctx):
        k, c = self.params["bars_on_other_side"], ctx.df.close
        v = ctx.ind.get("vwap").vwap
        below, above = (c < v).astype(float), (c > v).astype(float)
        day = ctx.df.index.to_series().groupby(ctx.days).cumcount()
        prior_below = below.shift(1).rolling(k).sum() == k
        prior_above = above.shift(1).rolling(k).sum() == k
        same_day = day >= k
        return frame(prior_below & same_day & (c > v), prior_above & same_day & (c < v),
                     c < v, c > v, ctx.df.low.rolling(k + 1).min(),
                     ctx.df.high.rolling(k + 1).max(), vwap=v)

    def explain(self, row, side):
        return (f"Close {'reclaimed' if side > 0 else 'lost'} session VWAP {row.vwap:.2f} after "
                f"{self.params['bars_on_other_side']} bars on the other side")
