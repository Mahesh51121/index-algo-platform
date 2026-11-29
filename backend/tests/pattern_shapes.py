"""SYNTHETIC, hand-drawn pattern shapes (daily bars) for detector tests. Not market data."""

from tests.synthetic import path_candles

BULLISH = {
    "PAT-01": [(0, 120), (20, 100), (30, 110), (40, 100), (55, 115)],
    "PAT-04": [(0, 130), (20, 110), (27, 118), (37, 104), (47, 118), (55, 110), (70, 125)],
    "PAT-06": [(0, 125), (20, 100), (30, 112), (40, 100), (50, 112), (60, 100), (80, 120)],
    "PAT-07": [(0, 100), (20, 100), (28, 115), (40, 112), (50, 125)],
    "PAT-09": [(0, 100), (20, 100), (27, 115), (29, 113), (31, 114.6), (33, 113.4),
               (35, 114.3), (37, 113.8), (45, 122)],
    "PAT-11": [(0, 90), (15, 110), (22, 100), (29, 110), (35, 104), (41, 110), (45, 107),
               (60, 120)],
    "PAT-13": [(0, 90), (15, 112), (22, 98), (29, 109), (36, 101), (43, 106), (58, 118)],
    "PAT-15": [(0, 125), (15, 115), (21, 103), (27, 109), (33, 98), (39, 101.5), (45, 95),
               (60, 110)],
    "PAT-16": [(0, 80), (20, 110), (26, 102), (32, 97), (38, 95.5), (42, 95.5), (48, 97),
               (54, 102), (60, 110), (66, 105), (80, 120)],
    "PAT-18": [(0, 90), (15, 110), (22, 100), (29, 110), (36, 100), (43, 110), (50, 100),
               (65, 118)],
    "PAT-19": [(0, 115), (14, 96), (19, 100), (25, 92), (32, 104), (38, 95), (44, 99),
               (47, 97.5), (60, 112)],
    "PAT-20": [(0, 100), (20, 100), (28, 110), (34, 104), (41, 99.5), (48, 97), (52, 96.5),
               (56, 97), (63, 99.5), (70, 104), (76, 108), (80, 112), (86, 115)],
}
# Bearish twins are exact reflections of the bullish drawings.
TWINS = {"PAT-02": "PAT-01", "PAT-03": "PAT-04", "PAT-05": "PAT-06", "PAT-08": "PAT-07",
         "PAT-10": "PAT-09", "PAT-12": "PAT-11", "PAT-14": "PAT-15", "PAT-17": "PAT-16"}
NEUTRAL_REFLECTED = {"PAT-13", "PAT-18", "PAT-19"}  # reflected copy breaks down instead


def reflect(df, k: float = 250.0):
    out = df.copy()
    out["open"], out["close"] = k - df.open, k - df.close
    out["high"], out["low"] = k - df.low, k - df.high
    out.attrs = dict(df.attrs)
    return out


def shape(pattern_id: str):
    """(frame, expected breakout direction)."""
    if pattern_id in TWINS:
        return reflect(path_candles(BULLISH[TWINS[pattern_id]])), "SHORT"
    return path_candles(BULLISH[pattern_id]), "LONG"


def all_ids():
    return sorted(set(BULLISH) | set(TWINS))
