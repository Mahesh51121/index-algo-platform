from app.core.enums import Timeframe
from app.strategies.base import BaseStrategy, cross_down, cross_up, frame


class PivotBreakout(BaseStrategy):
    id, name, family = "STR-11", "Pivot Breakout", "breakout"
    description = "Break of R1/S1 floor pivots from the previous period."
    entry_rules = ("BUY on a close crossing above R1; SELL below S1. Intraday and 1h use the "
                   "previous day; 1d uses the previous week.")
    exit_rules = "Close back through the central pivot."
    stop_logic = "Central pivot."
    default_params = {"daily_pivot_period": "week"}

    def warmup_bars(self):
        return 2

    def compute(self, ctx):
        period = self.params["daily_pivot_period"] if ctx.timeframe is Timeframe.D1 else "day"
        pp = ctx.ind.get("pivot_points", period=period)
        c = ctx.df.close
        # Only compare against the level of the same period as the previous bar.
        same = pp["pivot"] == pp["pivot"].shift(1)
        first_r = (c > pp.r1) & ~same & (ctx.df.open <= pp.r1)
        first_s = (c < pp.s1) & ~same & (ctx.df.open >= pp.s1)
        return frame((cross_up(c, pp.r1) & same) | first_r,
                     (cross_down(c, pp.s1) & same) | first_s,
                     c < pp["pivot"], c > pp["pivot"], pp["pivot"], pp["pivot"],
                     pivot=pp["pivot"], r1=pp.r1, s1=pp.s1)

    def explain(self, row, side):
        name, level = ("R1", row.r1) if side > 0 else ("S1", row.s1)
        return f"Close broke {name} at {level:.2f} (pivot {row['pivot']:.2f})"
