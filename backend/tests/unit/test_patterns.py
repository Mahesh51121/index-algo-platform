from datetime import date

import pytest

from app.core.enums import PatternStatus as S
from app.patterns.base import PatternConfig
from app.patterns.registry import PatternEngine, build_detectors
from tests.pattern_shapes import TWINS, NEUTRAL_REFLECTED, all_ids, reflect, shape
from tests.synthetic import path_candles, random_candles

PAIRS = {**TWINS, **{v: k for k, v in TWINS.items()}, "PAT-13": "PAT-13", "PAT-18": "PAT-18",
         "PAT-19": "PAT-19"}


def find(df, pid, engine=None):
    return [p for p in (engine or PatternEngine()).scan(df).patterns if p.pattern_id == pid]


def statuses(p):
    return [(h["status"], h["bar"]) for h in p.history]


def test_twenty_detectors_including_mandatory_ones():
    names = {k: d.name for k, d in build_detectors().items()}
    assert sorted(names) == [f"PAT-{i:02d}" for i in range(1, 21)]
    for pid in ("PAT-01", "PAT-02", "PAT-03", "PAT-04", "PAT-07", "PAT-08"):
        assert pid in names
    assert "Reverse Flag" in names["PAT-08"]


@pytest.mark.parametrize("pid", all_ids())
def test_each_pattern_detects_and_confirms_breakout(pid):
    df, want = shape(pid)
    (p,) = find(df, pid)
    assert p.lifecycle_status is S.BREAKOUT_CONFIRMED and p.direction.value == want
    assert 0 < p.quality_score <= 100
    assert p.boundary_high > p.boundary_low and p.lines
    bar = next(h["bar"] for h in p.history if h["status"] == "BREAKOUT_CONFIRMED")
    close = df.close.iloc[bar]
    assert (p.invalidation_price < close) if want == "LONG" else (p.invalidation_price > close)
    order = [h["status"] for h in p.history]
    assert order[0] == "DETECTED" and order.index("COMPLETED") < order.index(
        "BREAKOUT_CONFIRMED")
    assert p.detection_time <= p.completion_time <= p.breakout_time


# Reflection moves the price level; the percentage tolerance is the only level-dependent
# rule, so the exact-mirror check uses ATR tolerances alone.
LEVEL_FREE = PatternEngine(PatternConfig(price_tolerance_pct=1.0))


@pytest.mark.parametrize("pid", sorted(TWINS) + sorted(NEUTRAL_REFLECTED))
def test_reflected_drawing_gives_the_mirror_pattern(pid):
    df, _ = shape(PAIRS[pid] if pid in TWINS else pid)
    if pid in TWINS:
        df = reflect(df)
        original = find(reflect(df), PAIRS[pid], LEVEL_FREE)[0]
    else:
        original = find(df, pid, LEVEL_FREE)[0]
        df = reflect(df)
    (mirror,) = find(df, pid, LEVEL_FREE)
    assert statuses(mirror) == statuses(original)
    assert mirror.quality_score == pytest.approx(original.quality_score)
    assert mirror.direction is not original.direction


def test_double_bottom_lifecycle_neckline_and_evidence():
    (p,) = find(shape("PAT-01")[0], "PAT-01")
    assert statuses(p) == [("DETECTED", 39), ("FORMING", 39), ("COMPLETED", 43),
                           ("BREAKOUT_CONFIRMED", 51)]
    assert p.neckline == pytest.approx(110.3)
    assert p.evidence["pivots"][0][:2] == (20, "L") and p.evidence["height_atr"] > 2
    assert {ln["name"] for ln in p.lines} == {"neckline", "lower"}


def test_breakout_requires_a_completed_close_beyond_the_line():
    """Mandatory test 6. An intrabar spike through the neckline is not a breakout."""
    df = shape("PAT-01")[0]
    spiked = df.copy()
    spiked.iloc[51, spiked.columns.get_loc("close")] = 110.4   # below neckline + buffer
    spiked.iloc[51, spiked.columns.get_loc("high")] = 113.0
    (p,) = find(spiked, "PAT-01")
    assert ("BREAKOUT_CONFIRMED", 52) in statuses(p)
    assert not find(df.iloc[:51], "PAT-01")[0].breakout_confirmed
    assert find(df.iloc[:52], "PAT-01")[0].breakout_confirmed


@pytest.mark.parametrize("pid,points", [
    ("PAT-01", [(0, 120), (20, 100), (30, 110), (40, 94), (55, 115)]),            # unequal lows
    ("PAT-04", [(0, 130), (20, 110), (27, 118), (37, 110), (47, 118), (55, 110), (70, 125)]),
    ("PAT-07", [(0, 100), (20, 100), (28, 101.2), (40, 100.9), (50, 104)]),       # weak pole
    ("PAT-20", [(0, 100), (20, 100), (28, 110), (52, 96), (76, 110), (86, 115)]),  # V shape
    ("PAT-16", [(0, 80), (20, 110), (40, 95), (60, 110), (66, 105), (80, 120)]),   # V cup
    ("PAT-11", [(0, 90), (15, 110), (22, 100), (29, 116), (35, 104), (60, 120)]),  # not flat top
])
def test_near_misses_are_rejected(pid, points):
    """A near miss may briefly show as FORMING, but never completes or breaks out."""
    for p in find(path_candles(points), pid):
        assert "COMPLETED" not in [h["status"] for h in p.history], statuses(p)


def test_invalidation_and_expiry():
    broken = path_candles([(0, 120), (20, 100), (30, 110), (40, 100), (44, 104), (60, 90)])
    p = next(p for p in find(broken, "PAT-01") if p.evidence["pivots"][0][0] == 20)
    assert p.lifecycle_status is S.INVALIDATED and not p.breakout_confirmed
    assert ("COMPLETED", 43) in statuses(p)
    stalled = path_candles([(0, 120), (20, 100), (30, 110), (40, 100), (44, 106), (46, 104),
                            (48, 106), (50, 104), (52, 106), (54, 104), (56, 106), (58, 104),
                            (60, 106), (62, 104), (64, 106), (66, 104), (68, 106), (70, 104),
                            (72, 106), (74, 104), (76, 106), (78, 105), (90, 105)], wick=0.2)
    p = next(p for p in find(stalled, "PAT-01") if p.evidence["pivots"][0][0] == 20)
    assert p.lifecycle_status is S.EXPIRED and p.history[-1]["bar"] == 43 + 30


def test_failed_breakout_is_invalidated():
    df = path_candles([(0, 120), (20, 100), (30, 110), (40, 100), (52, 112), (64, 92)])
    (p,) = find(df, "PAT-01")
    assert [h["status"] for h in p.history][-2:] == ["BREAKOUT_CONFIRMED", "INVALIDATED"]
    assert p.history[-1]["reason"] == "failed breakout"


def test_higher_rank_structures_supersede_their_parts():
    triple = PatternEngine().scan(shape("PAT-06")[0]).patterns
    doubles = [p for p in triple if p.pattern_id == "PAT-01"]
    assert doubles and all(p.history[-1].get("reason") == "superseded" for p in doubles)
    cup = PatternEngine().scan(shape("PAT-16")[0]).patterns
    assert all(p.history[-1].get("reason") == "superseded"
               for p in cup if p.pattern_id == "PAT-20")


@pytest.fixture(scope="module")
def noisy(calendar):
    return random_candles(calendar, date(2026, 3, 2), date(2026, 8, 28), seed=11)


def event_rows(events, upto=None):
    return [(e.bar, e.status.value, e.key) for e in events if upto is None or e.bar < upto]


def test_scanner_is_causal_and_live_feed_equals_replay(noisy):
    """Mandatory tests 1, 6 and 9 for patterns."""
    full = PatternEngine().scan(noisy).events
    assert len(full) > 100
    for k in (700, 1500, 2300):
        assert event_rows(PatternEngine().scan(noisy.iloc[:k]).events) == event_rows(full, k)
    scanner = PatternEngine().scanner()
    for k in range(400, len(noisy) + 1, 137):
        scanner.feed(noisy.iloc[:k])
    scanner.feed(noisy)
    assert event_rows(scanner.events) == event_rows(full)
    with pytest.raises(ValueError):
        scanner.feed(noisy.iloc[:100])


def test_mirror_symmetry_on_noisy_data(noisy):
    ids = [f"PAT-{i:02d}" for i in range(1, 20)]  # PAT-20 has no listed twin
    a = PatternEngine(enabled=ids).scan(noisy).events
    b = PatternEngine(enabled=ids).scan(reflect(noisy, 2 * noisy.high.max())).events
    rows = lambda ev, swap: sorted((e.bar, e.status.value, PAIRS[e.pattern_id] if swap
                                    else e.pattern_id) for e in ev)
    assert rows(a, False) == rows(b, True)


def test_one_lifecycle_per_structure(noisy):
    result = PatternEngine().scan(noisy)
    for p in result.patterns:
        seq = [h["status"] for h in p.history]
        assert seq.count("BREAKOUT_CONFIRMED") <= 1 and seq.count("DETECTED") == 1
        terminal = [s for s in seq if s in ("INVALIDATED", "EXPIRED")]
        assert len(terminal) <= 1 and (not terminal or seq[-1] == terminal[0])
    assert len({p.key for p in result.patterns}) == len(result.patterns)


def test_config_validation():
    with pytest.raises(ValueError):
        PatternConfig(pivot_left=0)
    with pytest.raises(ValueError):
        PatternConfig(converge_ratio=1.5)
    with pytest.raises(ValueError):
        PatternEngine(enabled=["PAT-99"])
    strict = PatternEngine(PatternConfig(min_height_atr=50))
    assert find(shape("PAT-01")[0], "PAT-01", strict) == []
