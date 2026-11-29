from app.strategies.base import BaseStrategy, frame


class DonchianBreakout(BaseStrategy):
    id, name, family = "STR-05", "Donchian Breakout", "breakout"
    description = "Turtle-style break of the prior N-bar range."
    entry_rules = "BUY on the first close above the PRIOR entry_period high; SELL mirrored."
    exit_rules = "Close beyond the prior exit_period range on the opposite side."
    stop_logic = "Midpoint of the prior entry channel."
    default_params = {"entry_period": 20, "exit_period": 10}

    def warmup_bars(self):
        return self.params["entry_period"] + 2

    def compute(self, ctx):
        c = ctx.df.close
        entry = ctx.ind.get("donchian", period=self.params["entry_period"]).shift(1)
        leave = ctx.ind.get("donchian", period=self.params["exit_period"]).shift(1)
        above, below = c > entry.upper, c < entry.lower
        return frame(above & ~above.shift(1, fill_value=False),
                     below & ~below.shift(1, fill_value=False),
                     c < leave.lower, c > leave.upper, entry.middle, entry.middle,
                     channel_high=entry.upper, channel_low=entry.lower)

    def explain(self, row, side):
        level = row.channel_high if side > 0 else row.channel_low
        return (f"Close broke the prior {self.params['entry_period']}-bar "
                f"{'high' if side > 0 else 'low'} {level:.2f}")
