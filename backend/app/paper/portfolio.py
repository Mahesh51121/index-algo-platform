"""Virtual portfolio figures derived from simulation state and the latest close."""
from dataclasses import asdict, dataclass


@dataclass
class PortfolioView:
    starting_capital: float
    cash: float               # capital + realised P&L (all costs paid so far included)
    realized_pnl: float
    unrealized_pnl: float
    equity: float
    margin_blocked: float     # notional of open positions / max leverage
    available_balance: float  # equity - margin_blocked
    open_positions: int

    def to_dict(self) -> dict:
        return {k: round(v, 2) if isinstance(v, float) else v for k, v in asdict(self).items()}


def portfolio(state: dict, close: float | None, max_leverage: float) -> PortfolioView:
    capital, cash = state.get("capital", 0.0), state.get("cash", 0.0)
    positions = state.get("positions", [])
    unrealized = sum(p["direction"] * ((close or p["entry_price"]) - p["entry_price"])
                     * p["remaining"] for p in positions)
    margin = sum(p["entry_price"] * p["remaining"] for p in positions) / max_leverage
    equity = cash + unrealized
    return PortfolioView(capital, cash, cash - capital, unrealized, equity, margin,
                         equity - margin, len(positions))
