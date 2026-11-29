import pandas as pd


def true_range(df: pd.DataFrame) -> pd.Series:
    prev = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - prev).abs(), (df.low - prev).abs()],
                   axis=1).max(axis=1)
    return tr.where(prev.notna())


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    from app.indicators.trend import wilder
    return wilder(true_range(df), period)


def bollinger(close: pd.Series, period: int = 20, std: float = 2.0) -> pd.DataFrame:
    mid = close.rolling(period).mean()
    dev = close.rolling(period).std(ddof=0)
    return pd.DataFrame({"upper": mid + std * dev, "middle": mid, "lower": mid - std * dev,
                         "bandwidth": 2 * std * dev / mid})


def donchian(df: pd.DataFrame, period: int = 20) -> pd.DataFrame:
    upper, lower = df.high.rolling(period).max(), df.low.rolling(period).min()
    return pd.DataFrame({"upper": upper, "lower": lower, "middle": (upper + lower) / 2})


def keltner(df: pd.DataFrame, period: int = 20, atr_period: int = 10,
            multiplier: float = 2.0) -> pd.DataFrame:
    from app.indicators.trend import ema
    mid = ema(df.close, period)
    width = multiplier * atr(df, atr_period)
    return pd.DataFrame({"upper": mid + width, "middle": mid, "lower": mid - width})
