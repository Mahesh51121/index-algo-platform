"""Performance metrics from closed trades and the bar-close equity curve."""
import math

import numpy as np
import pandas as pd

from app.core.constants import IST


def _streak(wins: list[bool], value: bool) -> int:
    best = run = 0
    for w in wins:
        run = run + 1 if w == value else 0
        best = max(best, run)
    return best


def _clean(x):
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return None
    return round(float(x), 10)


def compute_metrics(trades: list[dict], equity: pd.Series, capital: float) -> dict:
    pnl = np.array([t["net_pnl"] for t in trades], float)
    wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
    gross_profit, gross_loss = float(wins.sum()), float(losses.sum())
    eq = equity.dropna()
    peak = eq.cummax()
    dd = eq - peak
    daily = eq.groupby(eq.index.tz_convert(IST).date).last()
    rets = daily.pct_change().dropna()
    if len(daily):
        rets = pd.concat([pd.Series([daily.iloc[0] / capital - 1]), rets], ignore_index=True)
    downside = rets[rets < 0]
    sharpe = rets.mean() / rets.std(ddof=1) * math.sqrt(252) if len(rets) > 1 and rets.std(ddof=1) > 0 else None
    down_dev = math.sqrt((downside ** 2).sum() / len(rets)) if len(rets) else 0
    sortino = rets.mean() / down_dev * math.sqrt(252) if down_dev > 0 else None
    hold = [(t["exit_time"] - t["entry_time"]).total_seconds() / 3600 for t in trades]
    out = {
        "total_trades": len(trades), "winning_trades": int(len(wins)),
        "losing_trades": int(len(losses)),
        "win_rate": len(wins) / len(trades) if trades else None,
        "gross_profit": gross_profit, "gross_loss": gross_loss,
        "net_pnl": float(pnl.sum()), "return_pct": float(pnl.sum()) / capital,
        "total_costs": float(sum(t["costs"] for t in trades)),
        "profit_factor": gross_profit / abs(gross_loss) if gross_loss < 0 else None,
        "expectancy": float(pnl.mean()) if len(pnl) else None,
        "average_win": float(wins.mean()) if len(wins) else None,
        "average_loss": float(losses.mean()) if len(losses) else None,
        "average_r_multiple": float(np.mean([t["r_multiple"] for t in trades])) if trades else None,
        "max_drawdown": float(dd.min()) if len(dd) else 0.0,
        "max_drawdown_pct": float((dd / peak).min()) if len(dd) else 0.0,
        "sharpe_ratio": sharpe, "sortino_ratio": sortino,
        "consecutive_wins": _streak([p > 0 for p in pnl], True),
        "consecutive_losses": _streak([p > 0 for p in pnl], False),
        "average_holding_hours": float(np.mean(hold)) if hold else None,
        "long_trades": sum(1 for t in trades if t["direction"] > 0),
        "short_trades": sum(1 for t in trades if t["direction"] < 0),
    }
    out = {k: _clean(v) if isinstance(v, (float, np.floating)) or v is None else v
           for k, v in out.items()}
    by_exit = pd.Series([t["exit_time"] for t in trades])
    if trades:
        local = pd.DatetimeIndex(by_exit).tz_convert(IST)
        series = pd.Series(pnl, index=local)
        monthly = series.groupby(local.strftime("%Y-%m")).sum()
        yearly = series.groupby(local.strftime("%Y")).sum()
    else:
        monthly = yearly = pd.Series(dtype=float)
    out["monthly"] = [{"period": k, "net_pnl": round(float(v), 2),
                       "return_pct": round(float(v) / capital, 6)} for k, v in monthly.items()]
    out["yearly"] = [{"period": k, "net_pnl": round(float(v), 2),
                      "return_pct": round(float(v) / capital, 6)} for k, v in yearly.items()]
    return out


def curves(equity: pd.Series, max_points: int = 2000) -> tuple[list, list]:
    eq = equity.dropna()
    if len(eq) > max_points:  # keep the extremes when thinning
        step = math.ceil(len(eq) / max_points)
        keep = set(range(0, len(eq), step)) | {int(np.argmin((eq - eq.cummax()).to_numpy())),
                                                len(eq) - 1}
        eq = eq.iloc[sorted(keep)]
    dd = eq - eq.cummax()
    pts = lambda s: [{"time": t.isoformat(), "value": round(float(v), 2)} for t, v in s.items()]
    return pts(eq), pts(dd)
