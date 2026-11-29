"""Zerodha charges for buying then selling NSE index options (one round trip).

Rates as published on zerodha.com/charges (F&O, options), read 29 Nov 2026. Verify them
against the page and your contract notes before relying on them.
"""
from pydantic import BaseModel, Field

CRORE = 1e7


class OptionCharges(BaseModel):
    brokerage_per_order: float = Field(20.0, ge=0)       # flat, per executed order
    stt_sell_pct: float = Field(0.15, ge=0)              # % of sell premium
    exchange_pct: float = Field(0.03553, ge=0)           # NSE, % of premium turnover
    sebi_per_crore: float = Field(10.0, ge=0)
    stamp_buy_pct: float = Field(0.003, ge=0)            # % of buy premium
    ipft_per_crore: float = Field(0.01, ge=0)
    gst_pct: float = Field(18.0, ge=0)                   # on brokerage + exchange + SEBI + IPFT
    slippage_pct: float = Field(0.5, ge=0)               # % of premium lost per side (spread)

    def round_trip(self, buy_value: float, sell_value: float, sell_orders: int = 1) -> dict:
        """Charges in rupees for one buy order and `sell_orders` sell orders (partial exits
        are separate orders, each paying brokerage) of the given total values."""
        turnover = buy_value + sell_value
        brokerage = (1 + sell_orders) * self.brokerage_per_order
        stt = sell_value * self.stt_sell_pct / 100
        exchange = turnover * self.exchange_pct / 100
        sebi = turnover * self.sebi_per_crore / CRORE
        ipft = turnover * self.ipft_per_crore / CRORE
        stamp = buy_value * self.stamp_buy_pct / 100
        gst = (brokerage + exchange + sebi + ipft) * self.gst_pct / 100
        parts = {"brokerage": brokerage, "stt": stt, "exchange": exchange, "sebi": sebi,
                 "ipft": ipft, "stamp": stamp, "gst": gst}
        parts = {k: round(v, 2) for k, v in parts.items()}
        parts["total"] = round(sum(parts.values()), 2)
        return parts
