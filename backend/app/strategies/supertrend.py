from app.strategies.base import BaseStrategy, frame


class SupertrendFlip(BaseStrategy):
    id, name, family = "STR-02", "Supertrend", "trend"
    description = "Trades a Supertrend direction flip."
    entry_rules = "BUY when direction flips from -1 to +1; SELL on the opposite flip."
    exit_rules = "Opposite flip."
    stop_logic = "Supertrend line."
    default_params = {"period": 10, "multiplier": 3.0}

    def warmup_bars(self):
        return 8 * self.params["period"]

    def compute(self, ctx):
        st = ctx.ind.get("supertrend", **self.params)
        d, prev = st.direction, st.direction.shift(1)
        up, down = (d == 1) & (prev == -1), (d == -1) & (prev == 1)
        return frame(up, down, down, up, st.supertrend.where(d == 1),
                     st.supertrend.where(d == -1), supertrend=st.supertrend, direction=d)

    def explain(self, row, side):
        return (f"Supertrend flipped {'bullish' if side > 0 else 'bearish'}; "
                f"line at {row.supertrend:.2f}")
