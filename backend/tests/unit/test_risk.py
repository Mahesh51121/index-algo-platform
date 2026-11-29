import numpy as np
import pytest
from pydantic import ValidationError

from app.backtesting.costs import CostConfig, charges, slip
from app.risk.position import SizingConfig, position_size
from app.risk.stop_loss import StopConfig, initial_stop
from app.risk.targets import TargetConfig, compute_targets
from app.risk.trailing import BarInputs, TrailConfig, TrailState, update
from app.risk.validation import RiskLimits, pre_trade_checks


def test_combined_stop_matches_spec_formula():
    cfg = StopConfig(method="combined", atr_multiple=2, buffer_atr=0.1)
    long = initial_stop(1, 100, cfg, atr=2, swing_low=97)
    assert long.price == pytest.approx(max(97 - 0.2, 100 - 4))
    short = initial_stop(-1, 100, cfg, atr=2, swing_high=103)
    assert short.price == pytest.approx(min(103 + 0.2, 100 + 4))


@pytest.mark.parametrize("method,kw,expected", [
    ("atr", {}, 96.0), ("swing", {"swing_low": 97}, 96.8),
    ("strategy", {"strategy_stop": 96}, 95.8), ("supertrend", {"supertrend": 98}, 97.8)])
def test_stop_methods(method, kw, expected):
    cfg = StopConfig(method=method, atr_multiple=2, buffer_atr=0.1)
    assert initial_stop(1, 100, cfg, atr=2, **kw).price == pytest.approx(expected)


@pytest.mark.parametrize("kw,reason", [
    ({"swing_low": 101}, "wrong side"),            # swing above entry
    ({"swing_low": 99.9}, "below"),                # risk too small
    ({"swing_low": 80}, "above"),                  # risk too large
])
def test_invalid_stops_rejected(kw, reason):
    """Mandatory test 5 (unit level)."""
    r = initial_stop(1, 100, StopConfig(method="swing", buffer_atr=0), atr=2, **kw)
    assert r.price is None and reason in r.rejected
    assert initial_stop(1, 100, StopConfig(), atr=np.nan).price is None
    strict = StopConfig(method="strategy", fallback_to_atr=False)
    assert initial_stop(1, 100, strict, atr=2).price is None


def test_targets():
    assert compute_targets(1, 100, 98, TargetConfig()) == [102, 104, 106]
    assert compute_targets(-1, 100, 103, TargetConfig(rr=[1.5], exit_fractions=[1])) == [95.5]
    for bad in ({"rr": [2, 1], "exit_fractions": [.5, .5]}, {"rr": [1], "exit_fractions": [.5, .6]},
                {"rr": [1, 2], "exit_fractions": [.7, .7]}, {"rr": [0], "exit_fractions": [1]}):
        with pytest.raises(ValidationError):
            TargetConfig(**bad)


def bar(h, l, c, atr=1.0, **kw):
    return BarInputs(h, l, c, atr, **kw)


def test_breakeven_then_chandelier():
    s = TrailState(1, 100, 98, 98, 100)
    cfg = TrailConfig(methods=["breakeven"], breakeven_trigger_r=1)
    assert update(s, bar(101, 99.5, 100.5), cfg) is None
    assert update(s, bar(102.2, 100.5, 101.8), cfg) == (100, "breakeven")
    ch = TrailConfig(methods=["chandelier"], chandelier_multiple=2)
    assert update(s, bar(106, 104, 105.5), ch) == (104, "chandelier")


@pytest.mark.parametrize("method,kw,expected", [
    ("atr", {}, 103.0), ("ema", {"ema": 103.5}, 103.5),
    ("supertrend", {"supertrend": 102.5, "supertrend_dir": 1}, 102.5),
    ("swing", {"swing_low": 102.8}, 102.8)])
def test_trailing_methods(method, kw, expected):
    s = TrailState(1, 100, 98, 98, 100)
    cfg = TrailConfig(methods=[method], atr_multiple=2)
    assert update(s, bar(105.2, 104, 105, **kw), cfg)[0] == pytest.approx(expected)


def test_ignores_wrong_side_candidates_and_short_mirror():
    s = TrailState(1, 100, 98, 98, 100)
    assert update(s, bar(101, 99, 99.5, ema=100), TrailConfig(methods=["ema"])) is None
    short = TrailState(-1, 100, 102, 102, 100)
    assert update(short, bar(97, 95.8, 96, ema=97.5), TrailConfig(methods=["ema"])) == \
        (97.5, "ema")


def test_stop_never_moves_unfavourably_under_random_paths():
    """Mandatory test 3 as a property over many random paths and configurations."""
    rng = np.random.default_rng(5)
    methods = ["atr", "ema", "supertrend", "swing", "chandelier", "breakeven"]
    for trial in range(300):
        d = 1 if trial % 2 else -1
        cfg = TrailConfig(methods=list(rng.choice(methods, rng.integers(1, 4), replace=False)),
                          atr_multiple=float(rng.uniform(.5, 4)))
        s = TrailState(d, 100, 100 - d * 2, 100 - d * 2, 100)
        price, last = 100.0, s.current
        for _ in range(60):
            price += rng.normal(0, 1)
            hi, lo = price + abs(rng.normal(0, .5)), price - abs(rng.normal(0, .5))
            update(s, bar(hi, lo, price, atr=float(rng.uniform(.5, 2)),
                          ema=price - d * rng.uniform(-1, 3),
                          supertrend=price - d * rng.uniform(-1, 3), supertrend_dir=d,
                          swing_low=lo - rng.uniform(0, 2), swing_high=hi + rng.uniform(0, 2)),
                   cfg)
            assert d * (s.current - last) >= -1e-12
            last = s.current


def test_position_size_and_limits():
    cfg = SizingConfig(risk_per_trade=0.01, lot_size=1, max_leverage=5)
    assert position_size(1_000_000, 20000, 19900, cfg) == 100
    assert position_size(1_000_000, 20000, 19999, cfg) == 250  # leverage cap
    assert position_size(1_000_000, 20000, 19900, SizingConfig(lot_size=65)) == 65
    assert position_size(1_000_000, 20000, 20000, cfg) == 0
    limits = RiskLimits(max_trades_per_day=2, daily_loss_limit_pct=0.02)
    assert pre_trade_checks(1, limits=limits, open_positions=0, trades_today=0, day_pnl=0,
                            day_start_equity=1e6, minutes_to_close=60) == []
    reasons = pre_trade_checks(-1, limits=RiskLimits(allow_short=False, max_trades_per_day=2),
                               open_positions=1, trades_today=2, day_pnl=-50_000,
                               day_start_equity=1e6, minutes_to_close=10)
    assert len(reasons) == 5


def test_charges_and_slippage():
    cfg = CostConfig()
    sell = charges(-1, 25000, 75, cfg)
    turnover = 25000 * 75
    assert sell["stt"] == pytest.approx(turnover * 0.0005)
    assert sell["brokerage"] == 20 and sell["stamp"] == 0
    assert sell["gst"] == pytest.approx(0.18 * (20 + turnover * 0.0000183 + turnover * 1e-6))
    buy = charges(1, 100, 1, cfg)
    assert buy["brokerage"] == pytest.approx(100 * 0.0003) and buy["stt"] == 0
    assert charges(1, 1, 1, CostConfig(preset="zero"))["total"] == 0
    assert slip(100, 1, CostConfig(slippage_bps=10)) == pytest.approx(100.1)
    assert slip(100, -1, CostConfig(slippage_bps=0, slippage_points=0.5)) == 99.5
    with pytest.raises(ValueError):
        CostConfig(preset="nope").rates()
