"""Flags, pennants and cup-and-handle (bullish geometry; twins are mirrored)."""
import numpy as np

from app.core.enums import Direction
from app.patterns.base import Geometry, PatternDetector, flat
from app.patterns.geometry import envelope, rounded_base, similarity


class _PoleAndConsolidation(PatternDetector):
    group = "continuation"
    every_bar = True
    emit_forming = False  # a pole without a classifiable consolidation is reported once

    @staticmethod
    def structure(m, t, cfg):
        """Strong impulse ending at the highest recent high, followed by consolidation."""
        lo = max(0, t - cfg.flag_max_bars)
        tip = lo + int(np.argmax(m.h[lo:t + 1]))
        bars = t - tip
        if bars < 2 or tip < 2:
            return None
        first = max(0, tip - cfg.pole_max_bars)
        base = first + int(np.argmin(m.l[first:tip]))
        a = m.atr[base]
        if not a > 0 or m.h[first:tip].max() > m.h[tip]:
            return None
        pole = m.h[tip] - m.l[base]
        path = np.abs(np.diff(m.c[base:tip + 1])).sum()
        efficiency = (m.c[tip] - m.c[base]) / path if path > 0 else 0.0
        if pole < cfg.pole_min_atr * a or efficiency < cfg.pole_min_efficiency:
            return None
        retrace = (m.h[tip] - m.l[tip + 1:t + 1].min()) / pole
        if retrace > cfg.flag_max_retrace:
            return None
        return base, tip, bars, a, pole, float(efficiency), float(retrace)

    def match(self, m, view, cfg):
        t = view.t
        s = self.structure(m, t, cfg)
        if not s:
            return None
        base, tip, bars, a, pole, efficiency, retrace = s
        xs = np.arange(tip + 1, t + 1)
        evidence = {"pole_atr": round(pole / a, 2), "pole_efficiency": round(efficiency, 2),
                    "retracement": round(retrace, 2), "consolidation_bars": int(bars)}
        components = {"trend": efficiency, "symmetry": 1 - retrace / cfg.flag_max_retrace}
        # Structural invalidation: retracing more than flag_max_retrace of the pole.
        invalid = flat(tip, m.h[tip] - cfg.flag_max_retrace * pole - cfg.invalidation_buffer_atr * a)
        deadline = tip + cfg.flag_max_bars
        if bars < cfg.flag_min_bars:
            if not self.emit_forming:
                return None
            return Geometry(
                start=base, anchors=(tip,), direction=Direction.LONG,
                boundary_high=float(m.h[tip]), boundary_low=float(m.l[base]),
                invalid_below=invalid, stage="FORMING", expires_at=deadline,
                components=components,
                evidence={**evidence, "note": "pole found; consolidation not yet classifiable "
                                              "as flag or pennant"})
        upper = envelope(xs, m.h[xs], upper=True)
        lower = envelope(xs, m.l[xs], upper=False)
        height = (upper.at(tip + 1) - lower.at(tip + 1) + upper.at(t) - lower.at(t)) / 2
        if height > 0.5 * pole or upper.at(t) <= lower.at(t) \
                or not self.shape(upper.slope / a, lower.slope / a, cfg):
            return None
        low = float(m.l[xs].min())
        return Geometry(
            start=base, anchors=(tip,), direction=Direction.LONG,
            boundary_high=float(m.h[tip]), boundary_low=low, up_trigger=upper,
            invalid_below=invalid, expires_at=deadline, components=components,
            evidence={**evidence, "upper_slope_atr": round(upper.slope / a, 4),
                      "lower_slope_atr": round(lower.slope / a, 4)},
            lines=(("pole", base, tip, _segment(base, m.l[base], tip, m.h[tip])),
                   ("upper", tip + 1, t, upper), ("lower", tip + 1, t, lower)))


def _segment(x1, y1, x2, y2):
    from app.patterns.base import Line
    return Line(int(x1), float(y1), float((y2 - y1) / (x2 - x1)))


class BullFlag(_PoleAndConsolidation):
    id, name = "PAT-07", "Bull Flag"
    supports_forming = True
    emit_forming = True

    def shape(self, upper, lower, cfg):  # parallel channel, flat or drifting against the pole
        return upper <= cfg.flat_slope_atr and lower <= cfg.flat_slope_atr \
            and abs(upper - lower) <= cfg.parallel_slope_atr


class BullishPennant(_PoleAndConsolidation):
    id, name = "PAT-09", "Bullish Pennant"

    def shape(self, upper, lower, cfg):  # small symmetrical convergence
        return upper < -cfg.flat_slope_atr and lower > cfg.flat_slope_atr


class CupAndHandle(PatternDetector):
    id, name, group, rank = "PAT-16", "Cup and Handle", "base", 2
    every_bar = True

    def match(self, m, view, cfg):
        t = view.t
        highs = [p for p in view.pivots if p.kind == "H"]
        for right in reversed(highs[-6:]):
            handle_bars = t - right.index
            if not 1 <= handle_bars <= cfg.handle_max_bars:
                continue
            for left in reversed([p for p in highs if p.index < right.index][-8:]):
                found = self._cup(m, left, right, t, cfg)
                if found:
                    return found
        return None

    def _cup(self, m, left, right, t, cfg):
        span = right.index - left.index
        a = m.atr[left.index]
        if not a > 0 or not cfg.cup_min_bars <= span <= cfg.cup_max_bars:
            return None
        ok, close = similarity(left.price, right.price, a, cfg.cup_rim_tolerance_atr,
                               cfg.price_tolerance_pct)
        if not ok:
            return None
        bottom = float(m.l[left.index:right.index + 1].min())
        depth = min(left.price, right.price) - bottom
        tolerance = cfg.price_tolerance_atr * a
        if depth < cfg.cup_min_depth_atr * a or \
                m.h[left.index + 1:right.index].max() > max(left.price, right.price) + tolerance:
            return None
        handle_low = float(m.l[right.index + 1:t + 1].min())
        retrace = (right.price - handle_low) / depth
        if retrace > cfg.handle_max_retrace or retrace < 0.1:
            return None
        if t > right.index + 1 and m.c[right.index + 1:t].max() > right.price:
            return None  # rim already broken before the handle was recognised
        shape = rounded_base(m, left.index, right.index, cfg, cfg.cup_min_r2)
        if not shape:
            return None
        forming = t - right.index < cfg.handle_min_bars
        neck = flat(right.index, right.price)
        return Geometry(
            start=left.index, anchors=(left.index, right.index), direction=Direction.LONG,
            boundary_high=max(left.price, right.price), boundary_low=bottom,
            up_trigger=None if forming else neck,
            # A handle deeper than handle_max_retrace of the cup is no longer a handle.
            invalid_below=flat(right.index, right.price - cfg.handle_max_retrace * depth
                               - cfg.invalidation_buffer_atr * a),
            neckline=neck, stage="FORMING" if forming else "COMPLETED",
            components={"symmetry": close, "fit": shape["r_squared"],
                        "trend": float(m.prior_trend(left.index, cfg) == "up")},
            evidence={**shape, "depth_atr": round(depth / a, 2), "cup_bars": span,
                      "handle_bars": int(t - right.index), "handle_retrace": round(retrace, 2)},
            lines=(("neckline", left.index, t, neck),))
