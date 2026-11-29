from datetime import timedelta

import numpy as np

from app.core.enums import Timeframe
from app.strategies.base import BaseStrategy, frame


class OpeningRangeBreakout(BaseStrategy):
    id, name, family = "STR-07", "Opening Range Breakout", "breakout"
    description = "Break of the first minutes' range; reset at every session open."
    entry_rules = ("First completed close beyond the opening range before the cutoff; at most "
                   "one signal per direction per session. Skips sessions with an incomplete "
                   "opening range.")
    exit_rules = "Close back through the range midpoint."
    stop_logic = "Range midpoint or opposite side (stop_reference)."
    default_params = {"range_minutes": 15, "cutoff_minutes": 240, "stop_reference": "mid"}
    timeframes = (Timeframe.M5, Timeframe.M15)

    def validate(self):
        if self.params["stop_reference"] not in ("mid", "opposite"):
            raise ValueError("stop_reference must be 'mid' or 'opposite'")

    def warmup_bars(self):
        return 2

    def compute(self, ctx):
        minutes, tf = self.params["range_minutes"], ctx.timeframe.minutes
        if minutes % tf:
            raise ValueError(f"range_minutes must be a multiple of {tf}")
        n = len(ctx.df)
        hi, lo = np.full(n, np.nan), np.full(n, np.nan)
        buy, sell = np.zeros(n, bool), np.zeros(n, bool)
        times = ctx.df.index.to_pydatetime()
        high, low, close = (ctx.df[k].to_numpy() for k in ("high", "low", "close"))
        day = None
        for i in range(n):
            if ctx.days[i] != day:
                day, start = ctx.days[i], i
                spec = ctx.calendar.session_for_data(day)
                done_long = done_short = False
            if spec is None:
                continue
            count = minutes // tf
            if i - start < count:
                continue
            expected = [spec.open + timedelta(minutes=tf * j) for j in range(count)]
            if list(times[start:start + count]) != expected:
                continue
            hi[i], lo[i] = high[start:start + count].max(), low[start:start + count].min()
            if ctx.close_times[i] > spec.open + timedelta(minutes=self.params["cutoff_minutes"]):
                continue
            if close[i] > hi[i] and not done_long:
                buy[i] = done_long = True
            elif close[i] < lo[i] and not done_short:
                sell[i] = done_short = True
        index = ctx.df.index
        hi_s = ctx.df.close * 0 + hi
        lo_s = ctx.df.close * 0 + lo
        mid = (hi_s + lo_s) / 2
        opposite = self.params["stop_reference"] == "opposite"
        out = frame(buy, sell, ctx.df.close < mid, ctx.df.close > mid,
                    lo_s if opposite else mid, hi_s if opposite else mid,
                    or_high=hi_s, or_low=lo_s)
        out.index = index
        return out

    def explain(self, row, side):
        level = row.or_high if side > 0 else row.or_low
        return (f"First close beyond the {self.params['range_minutes']}-minute opening range "
                f"{'high' if side > 0 else 'low'} {level:.2f}")
