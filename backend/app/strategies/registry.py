from app.strategies.adx import AdxPullback
from app.strategies.base import BaseStrategy
from app.strategies.bollinger import BollingerBreakout
from app.strategies.divergence import RsiDivergence
from app.strategies.donchian import DonchianBreakout
from app.strategies.ema import EmaCrossover
from app.strategies.ichimoku import IchimokuStrategy
from app.strategies.keltner import KeltnerBreakout
from app.strategies.macd import MacdMomentum
from app.strategies.mean_reversion import StatisticalMeanReversion
from app.strategies.orb import OpeningRangeBreakout
from app.strategies.pivot import PivotBreakout
from app.strategies.relative_strength import RelativeStrength
from app.strategies.rsi import RsiReversal
from app.strategies.supertrend import SupertrendFlip
from app.strategies.volume_breakout import VolumeBreakout
from app.strategies.vwap import VwapReclaim


class StrategyRegistry:
    def __init__(self):
        self._classes: dict[str, type[BaseStrategy]] = {}

    def register(self, cls: type[BaseStrategy]) -> None:
        if cls.id in self._classes:
            raise ValueError(f"duplicate strategy id {cls.id}")
        self._classes[cls.id] = cls

    def create(self, strategy_id: str, params: dict | None = None) -> BaseStrategy:
        if strategy_id not in self._classes:
            raise KeyError(f"unknown strategy {strategy_id}")
        return self._classes[strategy_id](params)

    def ids(self) -> list[str]:
        return sorted(self._classes)


registry = StrategyRegistry()
for _cls in (EmaCrossover, SupertrendFlip, RsiReversal, BollingerBreakout, DonchianBreakout,
             VwapReclaim, OpeningRangeBreakout, MacdMomentum, AdxPullback, RsiDivergence,
             PivotBreakout, VolumeBreakout, IchimokuStrategy, KeltnerBreakout,
             StatisticalMeanReversion, RelativeStrength):
    registry.register(_cls)
