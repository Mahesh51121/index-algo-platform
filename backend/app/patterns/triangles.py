"""Boundary-line patterns. One classifier assigns each structure to at most one type."""
import numpy as np

from app.core.enums import Direction
from app.patterns.base import Geometry, PatternDetector, Line
from app.patterns.geometry import fit_line


def classify(upper_slope: float, lower_slope: float, width_ratio: float, cfg) -> str | None:
    """Slopes are ATR per bar. width_ratio = end width / start width."""
    f = cfg.flat_slope_atr
    flat_u, flat_l = abs(upper_slope) <= f, abs(lower_slope) <= f
    if flat_u and flat_l:
        return "rectangle" if abs(1 - width_ratio) <= 1 - cfg.converge_ratio else None
    if width_ratio > cfg.converge_ratio:
        return None
    if flat_u and lower_slope > f:
        return "ascending"
    if flat_l and upper_slope < -f:
        return "descending"
    if upper_slope < -f and lower_slope > f:
        return "symmetrical"
    if upper_slope > f and lower_slope > f:
        return "rising_wedge"
    if upper_slope < -f and lower_slope < -f:
        return "falling_wedge"
    return None


def channel(m, view, cfg, count: int):
    """Fit boundaries through the last `count` confirmed pivots; None if they fit badly."""
    got = view.pivots[-count:]
    if len(got) < count or view.forming:
        return None
    highs = [p for p in got if p.kind == "H"]
    lows = [p for p in got if p.kind == "L"]
    if len(highs) < 2 or len(lows) < 2:
        return None
    start, end = got[0].index, got[-1].index
    a = m.atr[start]
    if not a > 0 or not 2 * cfg.min_separation <= end - start <= cfg.max_duration:
        return None
    upper = fit_line([p.index for p in highs], [p.price for p in highs])
    lower = fit_line([p.index for p in lows], [p.price for p in lows])
    tol = cfg.line_fit_tolerance_atr * a
    errors = [abs(p.price - upper.at(p.index)) for p in highs] + \
             [abs(p.price - lower.at(p.index)) for p in lows]
    width_start, width_end = upper.at(start) - lower.at(start), upper.at(end) - lower.at(end)
    if max(errors) > tol or width_start < cfg.min_height_atr * a or width_end <= 0:
        return None
    xs = np.arange(start, end + 1)
    closes = m.c[start:end + 1]
    if np.any(closes > upper.y1 + upper.slope * (xs - upper.x1) + tol) or \
            np.any(closes < lower.y1 + lower.slope * (xs - lower.x1) - tol):
        return None
    ratio = width_end / width_start
    kind = classify(upper.slope / a, lower.slope / a, ratio, cfg)
    return kind and {"kind": kind, "pivots": got, "upper": upper, "lower": lower, "atr": a,
                     "ratio": ratio, "fit": 1 - float(np.mean(errors)) / tol,
                     "width": width_start}


class ChannelPattern(PatternDetector):
    group = "channel"
    refit = True
    kind: str
    bias: Direction

    def match(self, m, view, cfg):
        for count in (5, 4):
            ch = channel(m, view, cfg, count)
            if ch and ch["kind"] == self.kind:
                return self._geometry(m, view, cfg, ch)
        return None

    def _geometry(self, m, view, cfg, ch):
        upper, lower, a, got = ch["upper"], ch["lower"], ch["atr"], ch["pivots"]
        start, end = got[0].index, got[-1].index
        long_ok = self.bias in (Direction.LONG, Direction.NEUTRAL)
        short_ok = self.bias in (Direction.SHORT, Direction.NEUTRAL)
        closing = lower.slope - upper.slope
        apex = int(upper.x1 + (upper.y1 - lower.at(upper.x1)) / closing) \
            if closing > 1e-9 and self.kind != "rectangle" else None
        buffer = cfg.invalidation_buffer_atr * a
        shifted = lambda ln, d: Line(ln.x1, ln.y1 + d, ln.slope)
        trend = m.prior_trend(start, cfg)
        wanted = {Direction.LONG: "down" if "wedge" in self.kind else "up",
                  Direction.SHORT: "up" if "wedge" in self.kind else "down"}.get(self.bias)
        return Geometry(
            start=start, anchors=tuple(p.index for p in got), direction=self.bias,
            boundary_high=float(max(p.price for p in got)),
            boundary_low=float(min(p.price for p in got)),
            up_trigger=upper if long_ok else None, down_trigger=lower if short_ok else None,
            invalid_below=shifted(lower, -buffer) if long_ok and not short_ok else None,
            invalid_above=shifted(upper, buffer) if short_ok and not long_ok else None,
            apex=apex,
            components={"fit": ch["fit"],
                        "trend": 0.5 if wanted is None else float(trend == wanted)},
            evidence={"upper_slope_atr": round(upper.slope / a, 4),
                      "lower_slope_atr": round(lower.slope / a, 4),
                      "width_ratio": round(ch["ratio"], 3), "prior_trend": trend,
                      "width_atr": round(ch["width"] / a, 2),
                      "duration_bars": end - start,
                      "pivots": [(p.index, p.kind, p.price) for p in got]},
            lines=(("upper", start, view.t, upper), ("lower", start, view.t, lower)))


class AscendingTriangle(ChannelPattern):
    id, name, kind, bias = "PAT-11", "Ascending Triangle", "ascending", Direction.LONG


class DescendingTriangle(ChannelPattern):
    id, name, kind, bias = "PAT-12", "Descending Triangle", "descending", Direction.SHORT


class SymmetricalTriangle(ChannelPattern):
    id, name, kind, bias = "PAT-13", "Symmetrical Triangle", "symmetrical", Direction.NEUTRAL


class Rectangle(ChannelPattern):
    id, name, kind, bias = "PAT-18", "Rectangle", "rectangle", Direction.NEUTRAL
