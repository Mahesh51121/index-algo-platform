"""Family voting: correlated sources inside one family count once."""
import numpy as np
import pandas as pd


def recent(signal: pd.Series, window: int) -> pd.Series:
    """Direction of the most recent non-zero signal within the last `window` bars."""
    MIXED = 9.0  # NaN on input means "sources disagreed on this bar"
    s = signal.astype(float)
    s = s.fillna(MIXED).where(s.fillna(MIXED) != 0)
    out = s.ffill(limit=window - 1).fillna(0.0)
    return out.where(out != MIXED)  # mixed stays NaN while it is the latest vote


def family_votes(sources: dict[str, pd.Series], families: dict[str, str],
                 window: int) -> pd.DataFrame:
    """Per family: +1, -1, 0, or NaN when members disagree (mixed)."""
    by_family: dict[str, list[pd.Series]] = {}
    for name, series in sources.items():
        by_family.setdefault(families[name], []).append(recent(series, window))
    out = {}
    for fam, members in by_family.items():
        stack = np.vstack([m.to_numpy() for m in members])
        with np.errstate(invalid="ignore"):
            pos, neg = (stack > 0).any(axis=0), (stack < 0).any(axis=0)
        mixed = np.isnan(stack).any(axis=0) | (pos & neg)
        vote = np.where(mixed, np.nan, pos.astype(float) - neg.astype(float))
        out[fam] = vote
    index = next(iter(sources.values())).index
    return pd.DataFrame(out, index=index)


def tally(votes: pd.DataFrame, weights: dict[str, float]) -> pd.DataFrame:
    w = pd.Series({f: weights.get(f, 1.0) for f in votes.columns})
    pos, neg, mixed = votes > 0, votes < 0, votes.isna()
    return pd.DataFrame({
        "bull_w": (pos * w).sum(axis=1), "bear_w": (neg * w).sum(axis=1),
        "mixed_w": (mixed * w).sum(axis=1), "n_bull": pos.sum(axis=1),
        "n_bear": neg.sum(axis=1), "n_mixed": mixed.sum(axis=1)})
