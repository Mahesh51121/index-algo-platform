"""Reversal patterns. Bullish geometry only; bearish twins are mirrored in the registry."""
from app.core.enums import Direction
from app.patterns.base import (Geometry, Line, Market, PatternConfig, PatternDetector, View,
                               flat)
from app.patterns.geometry import fit_line, rounded_base, similarity


def _bottom(m: Market, view: View, cfg: PatternConfig, pivots, lows, neckline: Line,
            invalid: float, components: dict, evidence: dict) -> Geometry:
    first, last = pivots[0], pivots[-1]
    highs = [p.price for p in pivots if p.kind == "H"]
    return Geometry(
        start=first.index, anchors=tuple(p.index for p in pivots), direction=Direction.LONG,
        boundary_high=max(highs), boundary_low=min(p.price for p in lows),
        up_trigger=neckline, invalid_below=flat(last.index, invalid), neckline=neckline,
        stage="FORMING" if view.forming else "COMPLETED",
        components={**components, "trend": 1.0},
        evidence={**evidence, "pivots": [(p.index, p.kind, p.price) for p in pivots]},
        lines=(("neckline", pivots[1].index, view.t, neckline),
               ("lower", lows[0].index, lows[-1].index,
                fit_line([p.index for p in lows], [p.price for p in lows]))))


class DoubleBottom(PatternDetector):
    id, name, group = "PAT-01", "W Pattern / Double Bottom", "reversal"
    supports_forming = True

    def match(self, m, view, cfg):
        got = self.tail(view, "LHL")
        if not got:
            return None
        l1, h, l2 = got
        a = m.atr[l1.index]
        if not a > 0 or not cfg.min_separation <= l2.index - l1.index <= cfg.max_duration:
            return None
        ok, close = similarity(l1.price, l2.price, a, cfg.price_tolerance_atr,
                               cfg.price_tolerance_pct)
        height = h.price - max(l1.price, l2.price)
        if not ok or height < cfg.min_height_atr * a or not m.came_from_above(
                l1.index, h.price, cfg):
            return None
        low = min(l1.price, l2.price)
        buffer = cfg.invalidation_buffer_atr * a
        if view.forming:  # the second low is not fixed yet: allow the whole tolerance band
            low = l1.price - cfg.price_tolerance_atr * a
        return _bottom(m, view, cfg, got, [l1, l2], flat(h.index, h.price), low - buffer,
                       {"symmetry": close}, {"height_atr": round(height / a, 2)})


class TripleBottom(PatternDetector):
    id, name, group, rank = "PAT-06", "Triple Bottom", "reversal", 2
    supports_forming = True

    def match(self, m, view, cfg):
        got = self.tail(view, "LHLHL")
        if not got:
            return None
        l1, h1, l2, h2, l3 = got
        a = m.atr[l1.index]
        if not a > 0 or l3.index - l1.index > cfg.max_duration or min(
                l2.index - l1.index, l3.index - l2.index) < cfg.min_separation:
            return None
        checks = [similarity(x.price, y.price, a, cfg.price_tolerance_atr,
                             cfg.price_tolerance_pct) for x, y in ((l1, l2), (l2, l3), (l1, l3))]
        # A clearly deeper middle low is a head: that is Inverse H&S, not a triple bottom.
        if not all(c[0] for c in checks) or \
                min(l1.price, l3.price) - l2.price >= cfg.head_min_atr * a:
            return None
        neck = max(h1.price, h2.price)
        height = neck - max(l1.price, l2.price, l3.price)
        if height < cfg.min_height_atr * a or not m.came_from_above(l1.index, h1.price, cfg):
            return None
        low = min(l1.price, l2.price, l3.price)
        if view.forming:
            low = min(l1.price, l2.price) - cfg.price_tolerance_atr * a
        return _bottom(m, view, cfg, got, [l1, l2, l3], flat(h1.index, neck),
                       low - cfg.invalidation_buffer_atr * a,
                       {"symmetry": sum(c[1] for c in checks) / 3},
                       {"height_atr": round(height / a, 2)})


class InverseHeadShoulders(PatternDetector):
    id, name, group, rank = "PAT-04", "Inverse Head and Shoulders", "reversal", 2
    supports_forming = True

    def match(self, m, view, cfg):
        got = self.tail(view, "LHLHL")
        if not got:
            return None
        ls, h1, head, h2, rs = got
        a = m.atr[ls.index]
        left, right = head.index - ls.index, rs.index - head.index
        if not a > 0 or rs.index - ls.index > cfg.max_duration \
                or rs.index - ls.index < cfg.min_separation \
                or not (left > 0 and right > 0 and 1 / 3 <= left / right <= 3):
            return None
        if min(ls.price, rs.price) - head.price < cfg.head_min_atr * a:
            return None
        ok, close = similarity(ls.price, rs.price, a, cfg.shoulder_tolerance_atr,
                               cfg.price_tolerance_pct)
        neck = fit_line([h1.index, h2.index], [h1.price, h2.price])
        if not ok or abs(neck.slope) > cfg.neckline_max_slope_atr * a:
            return None
        height = neck.at(head.index) - head.price
        if height < cfg.min_height_atr * a or not m.came_from_above(
                ls.index, h1.price, cfg):
            return None
        invalid = (head.price if view.forming else rs.price) - cfg.invalidation_buffer_atr * a
        return _bottom(m, view, cfg, got, [ls, head, rs], neck, invalid, {"symmetry": close},
                       {"height_atr": round(height / a, 2),
                        "neckline_slope_atr": round(neck.slope / a, 4),
                        "time_symmetry": round(left / right, 2)})


class Diamond(PatternDetector):
    id, name, group, rank = "PAT-19", "Diamond Reversal", "reversal", 3

    def match(self, m, view, cfg):
        got = view.pivots[-6:]
        if len(got) < 6 or view.forming:
            return None
        highs = [p for p in got if p.kind == "H"]
        lows = [p for p in got if p.kind == "L"]
        a = m.atr[got[0].index]
        if len(highs) != 3 or not a > 0 or got[-1].index - got[0].index > cfg.max_duration:
            return None
        step = 0.5 * a
        broadening = highs[1].price - highs[0].price >= step and \
            lows[0].price - lows[1].price >= step
        contracting = highs[1].price - highs[2].price >= step and \
            lows[2].price - lows[1].price >= step
        height = highs[1].price - lows[1].price
        if not (broadening and contracting) or height < cfg.min_height_atr * a:
            return None
        trend = m.prior_trend(got[0].index, cfg)
        if trend not in ("up", "down"):
            return None  # a reversal needs something to reverse
        up_line = fit_line([highs[1].index, highs[2].index], [highs[1].price, highs[2].price])
        low_line = fit_line([lows[1].index, lows[2].index], [lows[1].price, lows[2].price])
        top = trend == "up"
        buffer = cfg.invalidation_buffer_atr * a
        return Geometry(
            start=got[0].index, anchors=tuple(p.index for p in got),
            direction=Direction.SHORT if top else Direction.LONG,
            boundary_high=highs[1].price, boundary_low=lows[1].price,
            down_trigger=low_line if top else None, up_trigger=None if top else up_line,
            invalid_above=flat(highs[1].index, highs[1].price + buffer) if top else None,
            invalid_below=None if top else flat(lows[1].index, lows[1].price - buffer),
            apex=_apex(up_line, low_line),
            components={"trend": 1.0, "symmetry": 1 - min(1.0, abs(
                (highs[1].price - highs[0].price) - (highs[1].price - highs[2].price)) / height)},
            evidence={"variant": "diamond top" if top else "diamond bottom",
                      "prior_trend": trend, "height_atr": round(height / a, 2),
                      "pivots": [(p.index, p.kind, p.price) for p in got]},
            lines=(("upper", highs[0].index, highs[1].index,
                    fit_line([highs[0].index, highs[1].index],
                             [highs[0].price, highs[1].price])),
                   ("upper", highs[1].index, view.t, up_line),
                   ("lower", lows[0].index, lows[1].index,
                    fit_line([lows[0].index, lows[1].index], [lows[0].price, lows[1].price])),
                   ("lower", lows[1].index, view.t, low_line)))


def _apex(upper: Line, lower: Line) -> int | None:
    closing = lower.slope - upper.slope
    if closing <= 1e-12:
        return None
    return int(upper.x1 + (upper.y1 - lower.at(upper.x1)) / closing)


class RoundingBottom(PatternDetector):
    id, name, group = "PAT-20", "Rounding Bottom", "base"
    every_bar = True

    def match(self, m, view, cfg):
        t = view.t
        for rim in [p for p in reversed(view.pivots) if p.kind == "H"][:8]:
            span = t - rim.index
            if not cfg.rounding_min_bars <= span <= cfg.rounding_max_bars:
                continue
            a = m.atr[rim.index]
            window = m.l[rim.index:t + 1]
            bottom_at = int(window.argmin())
            bottom = float(window[bottom_at])
            depth = rim.price - bottom
            if not a > 0 or depth < cfg.cup_min_depth_atr * a \
                    or m.c[t] < bottom + cfg.rounding_recovery * depth \
                    or m.c[rim.index + 1:t + 1].max() > rim.price \
                    or not 0.3 <= bottom_at / span <= 0.7:
                continue
            shape = rounded_base(m, rim.index, t, cfg, cfg.rounding_min_r2)
            if not shape:
                continue
            neck = flat(rim.index, rim.price)
            return Geometry(
                start=rim.index, anchors=(rim.index,), direction=Direction.LONG,
                boundary_high=rim.price, boundary_low=bottom, up_trigger=neck,
                invalid_below=flat(rim.index, bottom + 0.4 * depth), neckline=neck,
                components={"fit": shape["r_squared"], "trend": float(
                    m.came_from_above(rim.index, rim.price, cfg))},
                evidence={**shape, "depth_atr": round(depth / a, 2), "bars": span},
                lines=(("neckline", rim.index, t, neck),))
        return None
