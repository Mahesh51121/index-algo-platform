"""Shared mathematics."""
import numpy as np

from app.patterns.base import Line, Market, PatternConfig


def similarity(a: float, b: float, atr: float, tol_atr: float, tol_pct: float
               ) -> tuple[bool, float]:
    """(within tolerance, closeness 0..1)."""
    limit = min(tol_atr * atr, tol_pct * abs(a))
    diff = abs(a - b)
    if limit <= 0:
        return diff == 0, float(diff == 0)
    return diff <= limit, float(max(0.0, 1 - diff / limit))


def fit_line(xs, ys) -> Line:
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    slope, intercept = np.polyfit(xs - xs[0], ys, 1)
    return Line(int(xs[0]), float(intercept), float(slope))


def envelope(xs, ys, upper: bool) -> Line:
    """Regression line shifted so every point is on or inside it."""
    line = fit_line(xs, ys)
    residual = np.asarray(ys) - np.array([line.at(int(x)) for x in xs])
    shift = residual.max() if upper else residual.min()
    return Line(line.x1, line.y1 + float(shift), line.slope)


def quadratic_fit(y: np.ndarray) -> tuple[float, float, float]:
    """(curvature, vertex position in 0..1 of the window, R^2)."""
    x = np.linspace(0, 1, len(y))
    a, b, c = np.polyfit(x, y, 2)
    residual = float(np.sum((y - (a * x * x + b * x + c)) ** 2))
    total = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - residual / total if total > 0 else 0.0
    return float(a), float(-b / (2 * a)) if a else -1.0, r2


def rounded_base(m: Market, start: int, end: int, cfg: PatternConfig, min_r2: float,
                 vertex_range=(0.25, 0.75)) -> dict | None:
    """U-shaped base between two bars (inclusive); rejects V shapes."""
    closes = m.c[start:end + 1]
    curvature, vertex, r2 = quadratic_fit(closes)
    if curvature <= 0 or r2 < min_r2 or not vertex_range[0] <= vertex <= vertex_range[1]:
        return None
    low, high = closes.min(), max(closes[0], closes[-1])
    fraction = float(np.mean(closes <= low + (high - low) / 3))
    if fraction < cfg.min_bottom_fraction:
        return None
    return {"r_squared": round(r2, 4), "vertex_position": round(vertex, 3),
            "bottom_fraction": round(fraction, 3)}
