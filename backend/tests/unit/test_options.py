import math
from datetime import date, datetime

import pandas as pd
import pytest

from app.core.constants import IST
from app.options.backtest import OptionsConfig, option_trades, summarize, vix_at
from app.options.charges import OptionCharges
from app.options.contracts import choose_contract, expiry_for, itm_strike
from app.options.pricing import bs_price


def test_itm_strikes_one_step_inside_atm():
    assert itm_strike("NIFTY", 25312, "CE") == 25250   # ATM 25300, call ITM is below
    assert itm_strike("NIFTY", 25312, "PE") == 25350   # put ITM is above
    assert itm_strike("BANKNIFTY", 57840, "CE") == 57700
    assert itm_strike("BANKNIFTY", 57840, "PE") == 57900


def test_nifty_weekly_tuesday_and_never_expiry_day():
    assert expiry_for("NIFTY", date(2026, 11, 19)) == date(2026, 11, 24)   # Thu -> next Tue
    assert expiry_for("NIFTY", date(2026, 11, 24)) == date(2026, 12, 1)    # Tue -> next week


def test_banknifty_monthly_last_tuesday_rolls_near_expiry():
    assert expiry_for("BANKNIFTY", date(2026, 11, 2)) == date(2026, 11, 24)
    assert expiry_for("BANKNIFTY", date(2026, 11, 24)) == date(2026, 12, 29)


def test_holiday_moves_expiry_to_previous_trading_day():
    holiday = date(2026, 11, 24)
    assert expiry_for("NIFTY", date(2026, 11, 19), lambda d: d != holiday) == date(2026, 11, 23)


def test_signal_direction_picks_call_or_put():
    when = datetime(2026, 11, 19, 10, 0, tzinfo=IST)
    assert choose_contract("NIFTY", 25312, 1, when).kind == "CE"
    put = choose_contract("NIFTY", 25312, -1, when)
    assert (put.kind, put.strike, put.expiry) == ("PE", 25350, date(2026, 11, 24))


def test_put_call_parity():
    s, k, t, v, r = 25300, 25250, 5 / 365, 0.13, 0.065
    c, p = bs_price(s, k, t, v, "CE", r), bs_price(s, k, t, v, "PE", r)
    assert c - p == pytest.approx(s - k * math.exp(-r * t), abs=1e-6)
    assert c > s - k  # an ITM call is worth more than its intrinsic value before expiry


def test_round_trip_charges_one_lot():
    ch = OptionCharges().round_trip(buy_value=150 * 65, sell_value=160 * 65)
    assert ch["brokerage"] == 40.0
    assert ch["stt"] == pytest.approx(160 * 65 * 0.0015, abs=0.01)
    assert 55 < ch["total"] < 75  # the ~Rs 60-70 per trade the user expects for one lot


def test_lot_tiers():
    cfg = OptionsConfig()
    assert [cfg.lots_for(c) for c in (95, 80, 79.9, 50, 49.9, 0)] == [10, 10, 5, 5, 2, 2]
    assert OptionsConfig(min_confidence=70).min_confidence == 70


def _trade(direction, entry, exit_, stop, target, t_in, t_out, sig):
    return {"trade_ref": "T1", "direction": direction, "entry_price": entry, "exit_price": exit_,
            "initial_sl": stop, "targets": [target], "entry_time": pd.Timestamp(t_in),
            "exit_time": pd.Timestamp(t_out), "signal_time": pd.Timestamp(sig),
            "exit_reason": "target"}


def test_option_trade_profits_when_index_moves_with_signal():
    sig = pd.Timestamp("2026-11-19T04:00Z")
    t = _trade(1, 25300, 25450, 25250, 25450, "2026-11-19T04:15Z", "2026-11-19T07:00Z", sig)
    vix = pd.Series([13.0], index=[pd.Timestamp("2026-11-18T09:45Z")])
    conf = pd.Series([85.0], index=[sig])
    out = option_trades([t], conf, vix, "NIFTY", OptionsConfig(), 1_000_000)
    assert len(out) == 1
    o = out[0]
    assert (o["kind"], o["strike"], o["lots"], o["quantity"]) == ("CE", 25250, 10, 650)
    assert o["premium_exit"] > o["premium_entry"] and o["net_pnl"] > 0
    assert o["net_pnl"] == pytest.approx(o["gross_pnl"] - o["charges"]["total"], abs=0.01)
    assert o["planned_rr_after_charges"] > 1
    s = summarize(out, 1_000_000, 1)
    assert s["win_rate"] == 1.0 and s["by_lots"][10]["trades"] == 1


def test_partial_exits_are_priced_per_leg_in_whole_lots_with_brokerage_each():
    sig = pd.Timestamp("2026-11-19T04:00Z")
    t = _trade(1, 25300, 25400, 25250, 25450, "2026-11-19T04:15Z", "2026-11-19T07:00Z", sig)
    t["legs"] = [{"time": "2026-11-19T05:00:00+00:00", "price": 25375, "quantity": 0.5,
                  "reason": "target_1"},
                 {"time": "2026-11-19T07:00:00+00:00", "price": 25450, "quantity": 0.5,
                  "reason": "target_2"}]
    vix = pd.Series([13.0], index=[pd.Timestamp("2026-11-18T09:45Z")])
    o = option_trades([t], pd.Series([60.0], index=[sig]), vix, "NIFTY", OptionsConfig(), 1e6)[0]
    assert [e["lots"] for e in o["exits"]] == [2, 3]
    assert o["exits"][1]["premium"] > o["exits"][0]["premium"]
    assert o["charges"]["brokerage"] == 60.0  # one buy + two sell orders


def test_below_min_confidence_is_skipped_and_vix_never_looks_ahead():
    sig = pd.Timestamp("2026-11-19T04:00Z")
    t = _trade(-1, 25300, 25200, 25350, 25150, "2026-11-19T04:15Z", "2026-11-19T07:00Z", sig)
    vix = pd.Series([13.0, 40.0], index=pd.to_datetime(["2026-11-19T04:00Z", "2026-11-19T04:30Z"]))
    assert vix_at(vix, pd.Timestamp("2026-11-19T04:15Z")) == 13.0
    conf = pd.Series([60.0], index=[sig])
    assert option_trades([t], conf, vix, "NIFTY", OptionsConfig(min_confidence=70), 1e6) == []
    assert option_trades([t], conf, vix, "NIFTY", OptionsConfig(), 1e6)[0]["lots"] == 5
