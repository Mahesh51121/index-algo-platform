from typing import Literal

from pydantic import BaseModel, Field


class SizingConfig(BaseModel):
    method: Literal["fixed_risk", "fixed_quantity"] = "fixed_risk"
    risk_per_trade: float = Field(0.01, gt=0, le=0.1, description="fraction of equity at risk")
    quantity: float = Field(1, gt=0)
    lot_size: int = Field(1, ge=1, description="set from the current exchange contract specs")
    max_leverage: float = Field(5.0, gt=0, description="notional / equity cap")


def position_size(equity: float, entry: float, stop: float, cfg: SizingConfig) -> int:
    """Units of the index (multiples of lot_size). 0 means the trade cannot be sized."""
    risk_per_unit = abs(entry - stop)
    if equity <= 0 or entry <= 0 or risk_per_unit <= 0:
        return 0
    units = cfg.quantity if cfg.method == "fixed_quantity" else \
        equity * cfg.risk_per_trade / risk_per_unit
    units = min(units, equity * cfg.max_leverage / entry)
    lots = int(units // cfg.lot_size)
    return lots * cfg.lot_size
