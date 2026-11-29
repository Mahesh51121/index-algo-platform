"""The 20 detectors and the bar-by-bar engine that runs their lifecycle."""
from dataclasses import dataclass, field

import pandas as pd

from app.core.enums import Direction, PatternStatus as S
from app.core.models import DetectedPattern
from app.patterns import confirmation as confirm
from app.patterns.base import Geometry, Market, Mirrored, PatternConfig, PatternDetector, View
from app.patterns.continuation import BullFlag, BullishPennant, CupAndHandle
from app.patterns.pivots import Pivot, ZigZag, swing_pivots
from app.patterns.reversal import (Diamond, DoubleBottom, InverseHeadShoulders, RoundingBottom,
                                   TripleBottom)
from app.patterns.triangles import (AscendingTriangle, DescendingTriangle, Rectangle,
                                    SymmetricalTriangle)
from app.patterns.wedges import FallingWedge, RisingWedge


def build_detectors() -> dict[str, PatternDetector]:
    items = [
        DoubleBottom(), Mirrored(DoubleBottom(), "PAT-02", "M Pattern / Double Top"),
        Mirrored(InverseHeadShoulders(), "PAT-03", "Head and Shoulders"),
        InverseHeadShoulders(),
        Mirrored(TripleBottom(), "PAT-05", "Triple Top"), TripleBottom(),
        BullFlag(), Mirrored(BullFlag(), "PAT-08", "Bear Flag (Reverse Flag)"),
        BullishPennant(), Mirrored(BullishPennant(), "PAT-10", "Bearish Pennant"),
        AscendingTriangle(), DescendingTriangle(), SymmetricalTriangle(),
        RisingWedge(), FallingWedge(),
        CupAndHandle(), Mirrored(CupAndHandle(), "PAT-17", "Inverse Cup and Handle"),
        Rectangle(), Diamond(), RoundingBottom(),
    ]
    return {d.id: d for d in sorted(items, key=lambda d: d.id)}


TERMINAL = (S.INVALIDATED, S.EXPIRED)


@dataclass
class _Candidate:
    detector: PatternDetector
    key: str
    geometry: Geometry
    status: S
    detected_at: int
    set_at: int
    anchors: set = field(default_factory=set)
    completed_at: int | None = None
    breakout_at: int | None = None
    breakout_dir: Direction | None = None
    ended_at: int | None = None
    quality: float = 0.0
    volume: dict = field(default_factory=dict)
    history: list = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.ended_at is None


@dataclass(frozen=True)
class PatternEvent:
    bar: int
    status: S
    key: str
    pattern_id: str
    pattern_name: str
    direction: Direction
    price: float
    invalidation: float
    quality: float
    start: int
    height: float


@dataclass
class ScanResult:
    patterns: list[DetectedPattern]
    events: list[PatternEvent]

    def breakouts(self) -> list[PatternEvent]:
        return [e for e in self.events if e.status is S.BREAKOUT_CONFIRMED]


class PatternEngine:
    """Factory for scanners. scan() replays a frame; PatternScanner.feed() continues one."""

    def __init__(self, config: PatternConfig | None = None, enabled: list[str] | None = None):
        self.cfg = config or PatternConfig()
        detectors = build_detectors()
        if enabled is not None:
            unknown = set(enabled) - set(detectors)
            if unknown:
                raise ValueError(f"unknown patterns {sorted(unknown)}")
            detectors = {k: v for k, v in detectors.items() if k in enabled}
        self.detectors = detectors

    def scanner(self) -> "PatternScanner":
        return PatternScanner(self.cfg, self.detectors)

    def scan(self, df: pd.DataFrame) -> ScanResult:
        sc = self.scanner()
        sc.feed(df)
        return sc.result(df)


class PatternScanner:
    """Bar-by-bar lifecycle. State after bar t depends only on bars <= t, so feeding a growing
    frame one candle at a time (LIVE) gives exactly the same result as one replay (TEST)."""

    def __init__(self, cfg: PatternConfig, detectors: dict[str, PatternDetector]):
        self.cfg, self.detectors = cfg, detectors
        self.next_t = 0
        self.zz = ZigZag()
        self.active: list[_Candidate] = []
        self.done: list[_Candidate] = []
        self.events: list[PatternEvent] = []
        self._first_time = None

    def feed(self, df: pd.DataFrame) -> list[PatternEvent]:
        """Process bars not yet seen. `df` must extend the frame previously fed."""
        if len(df) < self.next_t or (self._first_time is not None and len(df)
                                     and df.index[0] != self._first_time):
            raise ValueError("scanner must be fed a frame that extends the previous one")
        if len(df):
            self._first_time = df.index[0]
        cfg = self.cfg
        m = Market.from_frame(df, cfg)
        confirmed: dict[int, list[Pivot]] = {}
        for p in swing_pivots(df, cfg.pivot_left, cfg.pivot_right):
            if p.confirmed_index >= self.next_t:
                confirmed.setdefault(p.confirmed_index, []).append(p)
        before = len(self.events)
        for t in range(self.next_t, len(df)):
            self._step(m, df.index, t, confirmed.get(t))
        self.next_t = len(df)
        return self.events[before:]

    # ---- internals ----
    def _record(self, m, times, c: _Candidate, status: S, t: int, **extra):
        c.status = status
        c.history.append({"status": status.value, "bar": t,
                          "time": times[t].isoformat(), **extra})
        direction = c.breakout_dir or c.geometry.direction
        self.events.append(PatternEvent(
            t, status, c.key, c.detector.id, c.detector.name, direction, float(m.c[t]),
            confirm.invalidation_price(c.geometry, t, direction), c.quality,
            c.geometry.start, c.geometry.boundary_high - c.geometry.boundary_low))
        if status in TERMINAL:
            c.ended_at = t

    def _evaluate(self, m, times, c: _Candidate, t: int):
        cfg, g = self.cfg, c.geometry
        if c.status is S.BREAKOUT_CONFIRMED:
            # A failed breakout is judged against the side that did NOT break.
            level = confirm.invalidation_price(g, t, c.breakout_dir)
            failed = m.c[t] < level if c.breakout_dir is Direction.LONG else m.c[t] > level
            if failed:
                self._record(m, times, c, S.INVALIDATED, t, reason="failed breakout")
            elif t - c.breakout_at >= cfg.expiry_bars:
                self._record(m, times, c, S.EXPIRED, t, reason="post-breakout window elapsed")
            return
        if confirm.invalidated(m, t, g):
            self._record(m, times, c, S.INVALIDATED, t, reason="close beyond invalidation level")
            return
        if c.status is S.COMPLETED:
            side = confirm.breakout_direction(m, t, g, cfg)
            if side:
                c.breakout_at, c.breakout_dir = t, side
                c.volume = confirm.volume_check(m, t, cfg)
                trigger = g.up_trigger if side is Direction.LONG else g.down_trigger
                components = {**g.components, "breakout": min(
                    1.0, abs(m.c[t] - trigger.at(t)) / m.atr[t])}
                if c.volume["status"] != "unavailable":
                    components["volume"] = float(c.volume["status"] == "confirmed")
                c.quality = confirm.quality(components, cfg)
                self._record(m, times, c, S.BREAKOUT_CONFIRMED, t, direction=side.value,
                             volume=c.volume["status"])
                return
        since = c.completed_at if c.completed_at is not None else c.detected_at
        if t - since >= cfg.expiry_bars or (g.apex is not None and t >= g.apex) or (
                g.expires_at is not None and t >= g.expires_at):
            self._record(m, times, c, S.EXPIRED, t, reason="no breakout in time")

    def _offer(self, m, times, det: PatternDetector, g: Geometry, t: int):
        anchors = set(g.anchors)
        same = [c for c in self.active + self.done if c.detector.id == det.id
                and len(c.anchors & anchors) >= min(2, len(anchors))]
        live = next((c for c in same if c.active and c.status is not S.BREAKOUT_CONFIRMED),
                    None)
        if live is None and same:
            return  # this structure has already had its event
        if live is None:
            def overlap_needed(c):
                return 3 if det.group == "channel" else min(2, len(c.anchors), len(anchors))
            peers = [c for c in self.active if c.active and c.detector.id != det.id
                     and c.detector.group == det.group
                     and len(c.anchors & anchors) >= overlap_needed(c)
                     and c.geometry.direction in (g.direction, Direction.NEUTRAL)]
            if any(c.detector.rank > det.rank for c in peers):
                return
            stamp = "-".join(times[i].strftime("%Y%m%d%H%M") for i in sorted(anchors)[:2])
            key = f"{det.id}:{stamp}"
            live = _Candidate(det, key, g, S.DETECTED, t, t, anchors)
            live.quality = confirm.quality(g.components, self.cfg)
            for c in peers:
                if c.status is not S.BREAKOUT_CONFIRMED and (
                        det.rank > c.detector.rank or det.group == "channel"
                        or c.status is S.FORMING):
                    self._record(m, times, c, S.INVALIDATED, t, reason="superseded",
                                 superseded_by=key)
            self._record(m, times, live, S.DETECTED, t)
            self.active.append(live)
            if g.stage == "FORMING":
                self._record(m, times, live, S.FORMING, t)
            else:
                live.completed_at = t
                self._record(m, times, live, S.COMPLETED, t)
        elif live.status is S.FORMING:
            live.geometry, live.set_at = g, t
            live.anchors |= anchors
            live.quality = confirm.quality(g.components, self.cfg)
            if g.stage != "COMPLETED":
                return
            live.completed_at = t
            self._record(m, times, live, S.COMPLETED, t)
        elif det.refit and g.stage == "COMPLETED" and max(anchors) > max(live.anchors):
            live.geometry, live.set_at = g, t
            live.anchors |= anchors
            live.quality = confirm.quality(g.components, self.cfg)
        else:
            return
        # Pivot patterns can already break out on the bar that completes them; bar-fitted
        # patterns used bar t to draw their lines, so they wait for the next completed bar.
        if live.status is S.COMPLETED and not det.every_bar:
            self._evaluate(m, times, live, t)

    def _step(self, m, times, t: int, batch):
        changed = bool(batch) and self.zz.add(batch)
        for c in list(self.active):
            if c.active and c.set_at < t:
                self._evaluate(m, times, c, t)
        if m.atr[t] > 0 and self.zz.pivots:
            pivots = self.zz.pivots
            forming = _provisional(m, pivots, t, self.cfg)
            for det in self.detectors.values():
                g = det.match(m, View(t, pivots), self.cfg) if (det.every_bar or changed) \
                    else None
                if g is None and forming and det.supports_forming and not det.every_bar:
                    g = det.match(m, View(t, pivots + [forming], forming=True), self.cfg)
                if g:
                    self._offer(m, times, det, g, t)
        for c in [c for c in self.active if not c.active]:
            self.active.remove(c)
            self.done.append(c)

    def result(self, df: pd.DataFrame) -> ScanResult:
        m = Market.from_frame(df, self.cfg)
        patterns = [_export(df, m, c) for c in
                    sorted(self.done + self.active, key=lambda c: (c.detected_at, c.key))]
        return ScanResult(patterns, list(self.events))


def _provisional(m: Market, pivots: list[Pivot], t: int, cfg) -> Pivot | None:
    """Running extreme since the last confirmed pivot, while it is still unconfirmable."""
    last = pivots[-1]
    if t <= last.index:
        return None
    series = m.l if last.kind == "H" else m.h
    part = series[last.index + 1:t + 1]
    at = last.index + 1 + int(part.argmin() if last.kind == "H" else part.argmax())
    if t - at >= cfg.pivot_right:
        return None
    return Pivot(at, float(series[at]), "L" if last.kind == "H" else "H", t)


def _export(df: pd.DataFrame, m: Market, c: _Candidate) -> DetectedPattern:
    g, times, last = c.geometry, df.index, len(df) - 1
    end = c.ended_at if c.ended_at is not None else last
    ref = c.breakout_at if c.breakout_at is not None else end
    direction = c.breakout_dir or g.direction
    stamp = lambda i: None if i is None else times[i].to_pydatetime()
    lines = []
    for name, a, b, line in g.lines:
        b = min(max(b, ref), end) if b >= c.set_at else b
        lines.append({"name": name, "points": [
            {"time": times[i].isoformat(), "price": round(line.at(i), 4)} for i in (a, b)]})
    evidence = {**g.evidence, "quality_components": g.components}
    if c.volume:
        evidence["breakout_volume"] = c.volume
    return DetectedPattern(
        pattern_id=c.detector.id, pattern_name=c.detector.name,
        instrument=df.attrs["instrument"], timeframe=df.attrs["timeframe"],
        start_time=stamp(g.start), detection_time=stamp(c.detected_at),
        completion_time=stamp(c.completed_at), breakout_time=stamp(c.breakout_at),
        end_time=stamp(c.ended_at), direction=direction, boundary_high=g.boundary_high,
        boundary_low=g.boundary_low,
        neckline=float(g.neckline.at(ref)) if g.neckline else None,
        breakout_confirmed=c.breakout_at is not None,
        invalidation_price=confirm.invalidation_price(g, ref, direction),
        quality_score=c.quality, evidence=evidence, lifecycle_status=c.status,
        history=c.history, lines=lines, key=c.key)
