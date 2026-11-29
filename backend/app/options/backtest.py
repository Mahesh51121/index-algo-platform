"""Option backtest: replay index signals as bought ITM calls/puts with tiered lots.

The index simulation decides WHEN to enter and exit (signal, stop, 1:3 target, breakeven
trail). Each trade is then priced as an option: premium at entry and exit from Black-Scholes
with India VIX as volatility, Zerodha charges and spread slippage on top. Lots come from the
signal's confidence (the aggregator's 0-100 rule-agreement score, not a probability of profit).
"""
from datetime import datetime

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, model_validator

from app.options.charges import OptionCharges
from app.options.contracts import choose_contract
from app.options.pricing import bs_price, years_to


class LotTier(BaseModel):
    min_confidence: float = Field(ge=0, le=100)
    lots: int = Field(ge=1)


class OptionsConfig(BaseModel):
    itm_steps: int = Field(1, ge=0, le=5)
    # Checked top-down: the first tier whose min_confidence the signal reaches sets the lots.
    tiers: list[LotTier] = [LotTier(min_confidence=80, lots=10),
                            LotTier(min_confidence=50, lots=5),
                            LotTier(min_confidence=0, lots=2)]
    min_confidence: float = Field(0, ge=0, le=100)   # skip signals below this
    lot_size: dict[str, int] = {"NIFTY": 65, "BANKNIFTY": 30}
    strike_step: dict[str, int] = {"NIFTY": 50, "BANKNIFTY": 100}
    # India VIX measures NIFTY volatility; Bank Nifty options usually trade at higher IV.
    iv_multiplier: dict[str, float] = {"NIFTY": 1.0, "BANKNIFTY": 1.25}
    rate: float = 0.065
    charges: OptionCharges = OptionCharges()

    @model_validator(mode="after")
    def _sorted(self):
        self.tiers = sorted(self.tiers, key=lambda t: -t.min_confidence)
        return self

    def lots_for(self, confidence: float) -> int:
        for tier in self.tiers:
            if confidence >= tier.min_confidence:
                return tier.lots
        return 0


def vix_at(vix: pd.Series, when: pd.Timestamp) -> float:
    """Latest India VIX close at or before `when` (never a later value)."""
    pos = vix.index.searchsorted(when, side="right") - 1
    if pos < 0:
        raise ValueError(f"no India VIX data at or before {when}")
    return float(vix.iloc[pos])


def option_trades(index_trades: list[dict], confidence: pd.Series, vix: pd.Series,
                  underlying: str, cfg: OptionsConfig, capital: float,
                  is_trading_day=None) -> list[dict]:
    out, equity = [], capital
    lot_size = cfg.lot_size[underlying]
    for t in sorted(index_trades, key=lambda x: x["entry_time"]):
        sig = pd.Timestamp(t["signal_time"])
        conf = float(confidence.get(sig, np.nan)) if len(confidence) else np.nan
        conf = 0.0 if not np.isfinite(conf) else conf
        if conf < cfg.min_confidence:
            continue
        lots = cfg.lots_for(conf)
        if lots == 0:
            continue
        t_in, t_out = pd.Timestamp(t["entry_time"]), pd.Timestamp(t["exit_time"])
        c = choose_contract(underlying, float(t["entry_price"]), int(t["direction"]),
                            t_in.to_pydatetime(), is_trading_day, cfg.itm_steps,
                            cfg.strike_step[underlying])
        exp = c.expiry_at()
        iv_in = vix_at(vix, t_in) / 100 * cfg.iv_multiplier[underlying]
        iv_out = vix_at(vix, t_out) / 100 * cfg.iv_multiplier[underlying]

        def px(spot, when, iv):
            return bs_price(spot, c.strike, years_to(exp, when.to_pydatetime()), iv, c.kind,
                            cfg.rate)

        mid_in = px(float(t["entry_price"]), t_in, iv_in)
        slip = cfg.charges.slippage_pct / 100
        buy = mid_in * (1 + slip)
        affordable = int(equity // max(buy * lot_size, 1e-9))
        if affordable < lots:
            lots = affordable
        if lots <= 0:
            continue
        qty = lots * lot_size
        # Price every exit leg (partial target, stop, session close) at its own time and
        # index price; whole lots only, the last leg takes the remainder.
        legs = t.get("legs") or [{"time": t_out.isoformat(), "price": t["exit_price"],
                                  "quantity": 1.0}]
        total_q = sum(float(leg["quantity"]) for leg in legs) or 1.0
        left, sells, sell_value = lots, [], 0.0
        for k, leg in enumerate(legs):
            n = left if k == len(legs) - 1 else min(left, int(lots * float(leg["quantity"]) / total_q))
            left -= n
            if n <= 0:
                continue
            when = pd.Timestamp(leg["time"])
            when = when.tz_localize("UTC") if when.tzinfo is None else when
            iv = vix_at(vix, when) / 100 * cfg.iv_multiplier[underlying]
            prem = px(float(leg["price"]), when, iv) * (1 - slip)
            sells.append({"time": when.isoformat(), "lots": n, "premium": round(prem, 2),
                          "reason": leg.get("reason")})
            sell_value += prem * n * lot_size
        sell = sell_value / qty
        ch = cfg.charges.round_trip(buy * qty, sell_value, sell_orders=len(sells))
        gross = sell_value - buy * qty
        net = gross - ch["total"]
        equity += net
        # Planned risk and reward in premium terms at entry (stop and final 1:3 target).
        stop_prem = px(float(t["initial_sl"]), t_in, iv_in)
        tgt = (t.get("targets") or [None])[-1]
        tgt_prem = px(float(tgt), t_in, iv_in) if tgt is not None else np.nan
        risk_rs = max(buy - stop_prem, 0.0) * qty + ch["total"]
        reward_rs = (tgt_prem - buy) * qty - ch["total"] if np.isfinite(tgt_prem) else np.nan
        out.append({
            "trade_ref": t["trade_ref"], "contract": c.symbol, "kind": c.kind,
            "strike": c.strike, "expiry": c.expiry.isoformat(), "confidence": round(conf, 1),
            "lots": lots, "quantity": qty, "signal_time": sig.isoformat(),
            "entry_time": t_in.isoformat(), "exit_time": t_out.isoformat(),
            "spot_entry": round(float(t["entry_price"]), 2),
            "spot_exit": round(float(t["exit_price"]), 2),
            "iv_entry_pct": round(100 * iv_in, 2),
            "premium_entry": round(buy, 2), "premium_exit": round(sell, 2), "exits": sells,
            "gross_pnl": round(gross, 2), "charges": ch, "net_pnl": round(net, 2),
            "planned_risk_rs": round(risk_rs, 2),
            "planned_reward_rs": None if not np.isfinite(reward_rs) else round(reward_rs, 2),
            "planned_rr_after_charges": None if not np.isfinite(reward_rs) or risk_rs <= 0
            else round(reward_rs / risk_rs, 2),
            "exit_reason": t["exit_reason"], "equity_after": round(equity, 2)})
    return out


def summarize(trades: list[dict], capital: float, sessions: int) -> dict:
    if not trades:
        return {"total_trades": 0}
    net = np.array([t["net_pnl"] for t in trades])
    eq = capital + np.cumsum(net)
    peak = np.maximum.accumulate(np.r_[capital, eq])[1:]
    dd = (eq - peak) / peak
    wins, losses = net[net > 0], net[net <= 0]
    rr = [t["planned_rr_after_charges"] for t in trades if t["planned_rr_after_charges"]]
    by_lots = {}
    for t in trades:
        b = by_lots.setdefault(t["lots"], {"trades": 0, "wins": 0, "net_pnl": 0.0})
        b["trades"] += 1
        b["wins"] += t["net_pnl"] > 0
        b["net_pnl"] = round(b["net_pnl"] + t["net_pnl"], 2)
    return {
        "total_trades": len(trades), "trades_per_day": round(len(trades) / max(sessions, 1), 2),
        "win_rate": round(len(wins) / len(trades), 4),
        "net_pnl": round(float(net.sum()), 2),
        "gross_pnl": round(sum(t["gross_pnl"] for t in trades), 2),
        "total_charges": round(sum(t["charges"]["total"] for t in trades), 2),
        "avg_charges_per_trade": round(sum(t["charges"]["total"] for t in trades) / len(trades), 2),
        "profit_factor": round(float(wins.sum() / -losses.sum()), 3) if losses.sum() < 0 else None,
        "average_win": round(float(wins.mean()), 2) if len(wins) else 0.0,
        "average_loss": round(float(losses.mean()), 2) if len(losses) else 0.0,
        "max_drawdown_pct": round(float(dd.min()), 4),
        "return_pct": round(float(net.sum() / capital), 4),
        "avg_planned_rr_after_charges": round(float(np.mean(rr)), 2) if rr else None,
        "by_lots": by_lots,
    }


def confidence_series(analysis) -> pd.Series:
    return analysis.frame["quality"].astype(float)


def as_utc(ts: datetime) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
