"""Chronological bar-by-bar simulation. At bar i only bars <= i are used; orders placed at a
bar's close execute from the next bar."""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.backtesting.costs import CostConfig, charges, slip
from app.backtesting.execution import Bar, stop_exit, target_hit
from app.core.enums import EventType
from app.data.calendar import ExchangeCalendar
from app.data.frames import session_dates
from app.risk.position import position_size
from app.risk.stop_loss import initial_stop
from app.risk.targets import compute_targets
from app.risk.trailing import BarInputs, TrailState, update
from app.risk.validation import RiskConfig, pre_trade_checks


@dataclass
class SignalArrays:
    """Everything the loop needs from a signal source, aligned to the candle frame."""
    label: str
    action: np.ndarray            # +1 / -1 / 0 at each bar close
    exit_long: np.ndarray
    exit_short: np.ndarray
    stop_long: np.ndarray         # strategy / pattern invalidation levels
    stop_short: np.ndarray
    quality: np.ndarray | None = None


@dataclass
class Market:
    df: pd.DataFrame
    atr: np.ndarray
    ema: np.ndarray
    supertrend: np.ndarray
    st_dir: np.ndarray
    swing_low_entry: np.ndarray
    swing_high_entry: np.ndarray
    swing_low_trail: np.ndarray
    swing_high_trail: np.ndarray
    last_of_session: np.ndarray
    session_end_bar: np.ndarray     # bar closes at the continuous-session end
    minutes_to_close: np.ndarray
    session: np.ndarray
    close_time: list


@dataclass
class Position:
    ref: str
    direction: int
    entry_bar: int
    entry_time: object
    entry_price: float
    quantity: float
    remaining: float
    initial_stop: float
    trail: TrailState
    targets: list[float]
    fractions: list[float]
    hit: list[bool]
    signal_bar: int
    stop_method: str
    entry_costs: float
    legs: list = field(default_factory=list)
    exit_pending: str | None = None
    key: str = ""


@dataclass
class Order:
    direction: int
    signal_bar: int
    method: str
    level: float | None
    expires: int
    key: str
    confirm_from: float | None = None


class Simulation:
    def __init__(self, market: Market, signals: SignalArrays, risk: RiskConfig,
                 costs: CostConfig, capital: float, intraday: bool,
                 use_strategy_exits: bool, opposite_signal: str,
                 sub_bars: dict | None = None):
        self.m, self.s, self.risk, self.costs = market, signals, risk, costs
        self.capital, self.cash, self.intraday = capital, capital, intraday
        self.use_exits, self.opposite = use_strategy_exits, opposite_signal
        self.sub_bars = sub_bars or {}
        self.positions: list[Position] = []
        self.orders: list[Order] = []
        self.trades: list[dict] = []
        self.events: list[dict] = []
        self.equity = np.full(len(market.df), np.nan)
        self.seen_keys: set[str] = set()
        self.day_stats: dict = {}
        self.warnings: list[str] = []
        self._n = 0
        self._ref_seq = 0
        self.listener = None  # optional callable(event) for live persistence
        self.growing = False  # True for paper trading: more bars will follow the last one

    # ---- helpers ----
    def event(self, event_type: EventType, i: int, ref: str | None = None, **payload):
        self._n += 1
        self.events.append({"sequence": self._n, "event_type": event_type.value,
                            "trade_ref": ref,
                            "bar": i, "time": self.m.df.index[i].isoformat(),
                            "payload": payload})
        if self.listener:
            self.listener(self.events[-1])

    def bar(self, i) -> Bar:
        r = self.m.df.iloc[i]
        return Bar(r.open, r.high, r.low, r.close)

    def day(self, i):
        d = self.m.session[i]
        if d not in self.day_stats:
            self.day_stats[d] = {"trades": 0, "pnl": 0.0, "start_equity": self.mark(i - 1)}
        return self.day_stats[d]

    def mark(self, i) -> float:
        if i < 0:
            return self.capital
        c = self.m.df.close.iloc[i]
        return self.cash + sum(p.direction * (c - p.entry_price) * p.remaining
                               for p in self.positions)

    # ---- main loop ----
    def step(self, i: int, entries_blocked: str | None = None) -> None:
        """Process one completed bar. With `entries_blocked` (pause, readiness), pending
        entry orders are cancelled and no new ones are created; open positions are still
        managed (stops, targets, trailing, square-off)."""
        if entries_blocked:
            for o in list(self.orders):
                self.orders.remove(o)
                self.event(EventType.SIGNAL_REJECTED, i, reason=entries_blocked, key=o.key)
        if self.intraday and self.growing:
            # The previous session's closing bar never arrived: flatten at this open.
            for p in list(self.positions):
                if self.m.session[p.entry_bar] != self.m.session[i]:
                    self._exit(p, i, p.remaining, float(self.m.df.open.iloc[i]),
                               "missed_session_close", slipped=True)
        self._fill_orders(i)
        self._manage(i)
        self._close_of_bar(i)
        if entries_blocked:
            if self.s.action[i]:
                self.event(EventType.SIGNAL_REJECTED, i, reason=entries_blocked,
                           key=f"{self.s.label}:{self.m.df.index[i].isoformat()}:"
                               f"{int(self.s.action[i])}")
        else:
            self._new_signal(i)
        if i >= len(self.equity):
            self.equity = np.r_[self.equity, np.full(i + 1 - len(self.equity), np.nan)]
        self.equity[i] = self.mark(i)

    def run(self) -> None:
        n = len(self.m.df)
        for i in range(n):
            self.step(i)
        for p in list(self.positions):
            self._exit(p, n - 1, p.remaining, float(self.m.df.close.iloc[-1]), "end_of_data",
                       slipped=True)
        self.equity[-1] = self.cash if n else self.capital

    def _fill_orders(self, i: int) -> None:
        b = self.bar(i)
        for o in list(self.orders):
            if self.intraday and self.m.session[i] != self.m.session[o.signal_bar]:
                self.orders.remove(o)
                self.event(EventType.SIGNAL_REJECTED, i, reason="session ended before fill",
                           key=o.key)
                continue
            if i > o.expires:
                self.orders.remove(o)
                self.event(EventType.SIGNAL_REJECTED, i, reason="entry order expired", key=o.key)
                continue
            d, price, intrabar = o.direction, None, False
            if o.method == "next_open":
                price = slip(b.open, d, self.costs)
            elif o.method == "confirmation":
                if i == o.signal_bar + 1:  # wait for this bar to close in the signal direction
                    if d * (b.close - o.confirm_from) > 0:
                        o.method, o.expires = "next_open", i + 1
                    else:
                        self.orders.remove(o)
                        self.event(EventType.SIGNAL_REJECTED, i, reason="not confirmed",
                                   key=o.key)
                continue
            elif o.method == "breakout":  # stop-entry beyond the signal bar's extreme
                if d * (b.open - o.level) >= 0:
                    price = slip(b.open, d, self.costs)
                elif (b.high >= o.level) if d > 0 else (b.low <= o.level):
                    price, intrabar = slip(o.level, d, self.costs), True
            else:  # reference / pullback limit orders: no price improvement beyond the limit
                if d * (o.level - b.open) >= 0:
                    price = b.open
                elif (b.low <= o.level) if d > 0 else (b.high >= o.level):
                    price, intrabar = o.level, True
            if price is None:
                continue
            self.orders.remove(o)
            self._open(o, i, price, intrabar)

    def _open(self, o: Order, i: int, price: float, intrabar: bool) -> None:
        m, sb, d = self.m, o.signal_bar, o.direction
        stop = initial_stop(
            d, price, self.risk.stop, atr=m.atr[sb], swing_low=m.swing_low_entry[sb],
            swing_high=m.swing_high_entry[sb],
            strategy_stop=(self.s.stop_long if d > 0 else self.s.stop_short)[sb],
            supertrend=m.supertrend[sb] if m.st_dir[sb] == d else None)
        if stop.price is None:
            self.event(EventType.SIGNAL_REJECTED, i, reason=f"invalid initial SL: {stop.rejected}",
                       key=o.key, candidates=stop.candidates)
            return
        qty = position_size(self.mark(i - 1), price, stop.price, self.risk.sizing)
        if qty <= 0:
            self.event(EventType.SIGNAL_REJECTED, i, reason="position size below one lot",
                       key=o.key)
            return
        cost = charges(d, price, qty, self.costs)["total"]
        self.cash -= cost
        targets = compute_targets(d, price, stop.price, self.risk.targets)
        self._ref_seq += 1
        ref = f"T{self._ref_seq:05d}"
        p = Position(ref, d, i, m.df.index[i], price, qty, qty, stop.price,
                     TrailState(d, price, stop.price, stop.price,
                                price if intrabar else (m.df.high.iloc[i] if d > 0
                                                        else m.df.low.iloc[i])),
                     targets, list(self.risk.targets.exit_fractions),
                     [False] * len(targets), sb, stop.method, cost, key=o.key)
        p.trail.best = price
        self.positions.append(p)
        self.day(i)["trades"] += 1
        self.event(EventType.SIMULATED_ENTRY, i, ref, direction=d, price=round(price, 4),
                   quantity=qty, initial_sl=round(stop.price, 4), stop_method=stop.method,
                   targets=[round(t, 4) for t in targets], intrabar=intrabar,
                   signal_time=m.df.index[sb].isoformat(), source=self.s.label, costs=cost,
                   key=o.key)
        if intrabar:
            # Unknown order after an intrabar fill: apply the stop, never credit targets.
            hit = stop_exit(d, p.trail.current, Bar(price, m.df.high.iloc[i], m.df.low.iloc[i],
                                                    m.df.close.iloc[i]), self.costs)
            if hit and hit[1] == "stop":
                self._exit(p, i, p.remaining, hit[0], "stop_on_entry_bar", slipped=False)
            p.exit_pending = "checked"

    def _manage(self, i: int) -> None:
        b = self.bar(i)
        for p in list(self.positions):
            if p.exit_pending == "checked" and p.entry_bar == i:
                p.exit_pending = None
                continue
            if p.exit_pending and p.exit_pending != "checked":
                self._exit(p, i, p.remaining, slip(b.open, -p.direction, self.costs),
                           p.exit_pending, slipped=False)
                continue
            d, stop = p.direction, p.trail.current
            open_targets = [(k, t) for k, t in enumerate(p.targets) if not p.hit[k]]
            stop_fill = stop_exit(d, stop, b, self.costs)
            if stop_fill and stop_fill[1] == "stop_gap":
                self._exit(p, i, p.remaining, stop_fill[0], "stop_gap", slipped=False)
                continue
            gap_targets = [(k, t) for k, t in open_targets if d * (b.open - t) >= 0]
            for k, t in gap_targets:
                self._target(p, i, k, t, "target_gap")
            if p.remaining <= 0:
                continue
            reached = [(k, t) for k, t in open_targets if not p.hit[k] and target_hit(d, t, b)]
            if stop_fill and reached:
                self._resolve_intrabar(p, i, stop, stop_fill[0], reached)
                continue
            if stop_fill:
                self._exit(p, i, p.remaining, stop_fill[0], "stop", slipped=False)
                continue
            for k, t in reached:
                self._target(p, i, k, t, "target")

    def _resolve_intrabar(self, p: Position, i: int, stop: float, stop_price: float,
                          reached: list) -> None:
        """Stop and target(s) inside one bar. Replays lower-timeframe bars in order: each target
        is credited only if reached before the stop; a sub-bar touching both counts as stop.
        Without sub-bars the stop is assumed first."""
        d, sub = p.direction, self.sub_bars.get(i)
        if sub is None or sub.empty:
            self._exit(p, i, p.remaining, stop_price, "stop_ambiguous_bar", slipped=False)
            return
        pending = list(reached)
        for row in sub.itertuples():
            hit_stop = row.low <= stop if d > 0 else row.high >= stop
            touched = [(k, t) for k, t in pending
                       if (row.high >= t if d > 0 else row.low <= t)]
            if hit_stop:
                reason = "stop_ambiguous_bar" if touched else "stop_intrabar_resolved"
                self._exit(p, i, p.remaining, stop_price, reason, slipped=False)
                return
            for k, t in touched:
                self._target(p, i, k, t, "target")
                pending.remove((k, t))
            if p.remaining <= 0:
                return
        # Sub-bars never showed the stop although the bar did (data mismatch): assume stop.
        if p.remaining > 0:
            self._exit(p, i, p.remaining, stop_price, "stop_ambiguous_bar", slipped=False)

    def _target(self, p: Position, i: int, k: int, price: float, kind: str) -> None:
        p.hit[k] = True
        last = all(p.hit)
        lot = self.risk.sizing.lot_size  # partial exits stay whole lots
        part = int(p.quantity * p.fractions[k] // lot) * lot
        qty = p.remaining if last else min(p.remaining, part)
        self.event(EventType.TARGET_REACHED, i, p.ref, target=k + 1, price=round(price, 4),
                   fill=kind)
        if qty > 0:
            self._exit(p, i, qty, price, f"target_{k + 1}", slipped=False)

    def _exit(self, p: Position, i: int, qty: float, price: float, reason: str,
              slipped: bool) -> None:
        if slipped:
            price = slip(price, -p.direction, self.costs)
        qty = min(qty, p.remaining)
        cost = charges(-p.direction, price, qty, self.costs)["total"]
        gross = p.direction * (price - p.entry_price) * qty
        self.cash += gross - cost
        self.day(i)["pnl"] += gross - cost
        p.remaining -= qty
        p.legs.append({"bar": i, "time": self.m.df.index[i].isoformat(), "price": price,
                       "quantity": qty, "reason": reason, "gross": gross, "costs": cost})
        if p.remaining > 0:
            self.event(EventType.SIMULATED_EXIT, i, p.ref, price=round(price, 4), reason=reason,
                       quantity=qty, remaining=p.remaining, partial=True,
                       net_pnl=gross - cost)
            return
        self.positions.remove(p)
        filled = sum(leg["quantity"] for leg in p.legs)
        avg = sum(leg["price"] * leg["quantity"] for leg in p.legs) / filled
        costs = p.entry_costs + sum(leg["costs"] for leg in p.legs)
        net = sum(leg["gross"] for leg in p.legs) - costs
        risk_amount = abs(p.entry_price - p.initial_stop) * p.quantity
        self.trades.append({
            "trade_ref": p.ref, "source_id": self.s.label, "direction": p.direction,
            "signal_time": self.m.df.index[p.signal_bar], "entry_time": p.entry_time,
            "exit_time": self.m.df.index[i], "entry_bar": p.entry_bar, "exit_bar": i,
            "entry_price": p.entry_price, "exit_price": avg, "quantity": p.quantity,
            "initial_sl": p.initial_stop, "final_sl": p.trail.current,
            "targets": p.targets, "stop_method": p.stop_method, "costs": costs,
            "gross_pnl": net + costs, "net_pnl": net,
            "r_multiple": net / risk_amount if risk_amount else 0.0,
            "exit_reason": reason, "legs": p.legs, "sl_history": p.trail.history,
            "holding_bars": i - p.entry_bar})
        self.event(EventType.SIMULATED_EXIT, i, p.ref, price=round(avg, 4), reason=reason,
                   net_pnl=round(net, 2))

    def _close_of_bar(self, i: int) -> None:
        m = self.m
        for p in list(self.positions):
            if self.intraday and m.last_of_session[i]:
                reason = "session_close" if m.session_end_bar[i] else \
                    "session_close_data_ended_early"
                self._exit(p, i, p.remaining, float(m.df.close.iloc[i]), reason, slipped=True)
                continue
            if self.use_exits and (self.s.exit_long[i] if p.direction > 0 else
                                   self.s.exit_short[i]) and i > p.signal_bar:
                p.exit_pending = "strategy_exit"
            if self.opposite != "ignore" and self.s.action[i] == -p.direction:
                p.exit_pending = "opposite_signal"
            r = m.df.iloc[i]
            moved = update(p.trail, BarInputs(
                r.high, r.low, r.close, m.atr[i], m.ema[i], m.supertrend[i], m.st_dir[i],
                m.swing_low_trail[i], m.swing_high_trail[i]), self.risk.trailing)
            if moved:
                prev = p.trail.history[-1]["previous"]
                self.event(EventType.SL_UPDATED, i, p.ref, previous=round(prev, 4),
                           new=round(moved[0], 4), method=moved[1],
                           effective_from=m.close_time[i].isoformat())

    def _new_signal(self, i: int) -> None:
        d = int(self.s.action[i])
        if not d:
            return
        m = self.m
        key = f"{self.s.label}:{m.df.index[i].isoformat()}:{d}"
        if key in self.seen_keys:  # one signal can never create two trades
            return
        self.seen_keys.add(key)
        if self.intraday and (m.last_of_session[i] or (i == len(m.df) - 1
                                                        and not self.growing)):
            self.event(EventType.SIGNAL_REJECTED, i, reason="no next bar in this session",
                       key=key)
            return
        if i == len(m.df) - 1 and not self.growing:
            return
        same = [p for p in self.positions if p.direction == d]
        if same or any(o.direction == d for o in self.orders):
            self.event(EventType.SIGNAL_REJECTED, i, reason="position or order already open",
                       key=key)
            return
        if self.opposite == "exit" and any(p.direction == -d for p in self.positions):
            self.event(EventType.SIGNAL_REJECTED, i, key=key,
                       reason="opposite position is exiting; reversal disabled")
            return
        others = [p for p in self.positions if not p.exit_pending]
        day = self.day(i)
        reasons = pre_trade_checks(
            d, limits=self.risk.limits, open_positions=len(others) + len(self.orders),
            trades_today=day["trades"], day_pnl=day["pnl"],
            day_start_equity=day["start_equity"],
            minutes_to_close=m.minutes_to_close[i] if self.intraday else None)
        if reasons:
            self.event(EventType.SIGNAL_REJECTED, i, reason="; ".join(reasons), key=key)
            return
        e = self.risk.entry
        c, a = float(m.df.close.iloc[i]), m.atr[i]
        level = None
        if e.method == "breakout":
            level = (m.df.high.iloc[i] if d > 0 else m.df.low.iloc[i]) + d * e.breakout_buffer_atr * a
        elif e.method == "pullback":
            level = c - d * e.pullback_atr * a
        elif e.method == "reference":
            level = c - d * e.reference_offset_atr * a
        expires = i + (1 if e.method == "next_open" else 2 if e.method == "confirmation"
                       else e.valid_bars)
        self.orders.append(Order(d, i, e.method, level, expires, key, confirm_from=c))
        self.event(EventType.SIGNAL_GENERATED, i, direction=d, key=key, entry_method=e.method,
                   level=None if level is None else round(level, 4))


def build_market(df: pd.DataFrame, calendar: ExchangeCalendar, risk: RiskConfig,
                 timeframe) -> Market:
    from app.indicators.registry import IndicatorCache
    ind = IndicatorCache(df)
    st = ind.get("supertrend")
    days = session_dates(df.index)
    specs = {d: calendar.session_for_data(d) for d in set(days)}
    close_time = [specs[d].bar_close(t, timeframe) for t, d in zip(df.index.to_pydatetime(), days)]
    end_bar = np.array([ct >= specs[d].continuous_end for ct, d in zip(close_time, days)])
    # Square off on the bar that ends the continuous session; if a session's data stops
    # before that, on its last available bar (flagged in the exit reason). The final bar of
    # the frame is never assumed to end a session: in live use more bars are coming, and a
    # backtest closes everything at the end of its data anyway.
    last = end_bar | np.r_[days[1:] != days[:-1], False]
    to_close = np.array([(specs[d].continuous_end - ct).total_seconds() / 60
                         for ct, d in zip(close_time, days)])
    n_entry, n_trail = risk.stop.swing_lookback, risk.trailing.swing_lookback
    return Market(df, ind.get("atr").to_numpy(),
                  ind.get("ema", period=risk.trailing.ema_period).to_numpy(),
                  st.supertrend.to_numpy(), st.direction.to_numpy(),
                  df.low.rolling(n_entry).min().to_numpy(),
                  df.high.rolling(n_entry).max().to_numpy(),
                  df.low.rolling(n_trail).min().to_numpy(),
                  df.high.rolling(n_trail).max().to_numpy(),
                  last, end_bar, to_close, days, close_time)


# ---- state persistence (paper sessions survive restarts) ----
def _pos_to_dict(p: Position, index) -> dict:
    return {"signal_time": index[p.signal_bar].isoformat(), **{k: getattr(p, k) for k in (
        "ref", "direction", "entry_bar", "entry_price", "quantity", "remaining", "initial_stop",
        "targets", "fractions", "hit", "signal_bar", "stop_method", "entry_costs", "legs",
        "exit_pending", "key")},
        "entry_time": pd.Timestamp(p.entry_time).isoformat(),
        "trail": {"direction": p.trail.direction, "entry": p.trail.entry,
                  "initial": p.trail.initial, "current": p.trail.current,
                  "best": p.trail.best, "history": p.trail.history}}


def simulation_state(sim: Simulation) -> dict:
    """JSON-safe snapshot of everything needed to continue a simulation."""
    import json
    state = {
        "cash": sim.cash, "capital": sim.capital, "n": sim._n, "ref_seq": sim._ref_seq,
        "positions": [_pos_to_dict(p, sim.m.df.index) for p in sim.positions],
        "orders": [{**o.__dict__, "signal_time": sim.m.df.index[o.signal_bar].isoformat()}
                   for o in sim.orders],
        "seen_keys": sorted(sim.seen_keys)[-5000:],
        "day_stats": {str(k): v for k, v in sim.day_stats.items()},
    }
    return json.loads(json.dumps(state, default=float))


def restore_simulation(sim: Simulation, state: dict) -> None:
    from datetime import date as _date
    sim.cash, sim.capital = state["cash"], state["capital"]
    sim._n, sim._ref_seq = state["n"], state["ref_seq"]
    sim.seen_keys = set(state["seen_keys"])
    sim.day_stats = {_date.fromisoformat(k): v for k, v in state["day_stats"].items()}
    index = sim.m.df.index

    def at(stamp: str, fallback: int) -> int:
        """Bar indices are re-derived from timestamps: candles recovered into the past
        (gap recovery) must not shift saved positions onto the wrong bars."""
        pos = index.get_indexer([pd.Timestamp(stamp)])[0]
        return int(pos) if pos >= 0 else fallback

    sim.orders = []
    for o in state["orders"]:
        o = dict(o)
        sb = at(o.pop("signal_time"), o["signal_bar"])
        o["expires"] += sb - o["signal_bar"]
        o["signal_bar"] = sb
        sim.orders.append(Order(**o))
    sim.positions = []
    for d in state["positions"]:
        t = d["trail"]
        trail = TrailState(t["direction"], t["entry"], t["initial"], t["current"], t["best"],
                           t["history"])
        fields = {k: v for k, v in d.items() if k not in ("trail", "entry_time", "signal_time")}
        fields["signal_bar"] = at(d["signal_time"], d["signal_bar"])
        fields["entry_bar"] = at(d["entry_time"], d["entry_bar"])
        sim.positions.append(Position(trail=trail, entry_time=pd.Timestamp(d["entry_time"]),
                                      **fields))
