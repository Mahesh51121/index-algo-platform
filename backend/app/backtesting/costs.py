"""Transaction costs and slippage.

The index itself cannot be traded; charges model trading it through an index FUTURE at the
index price (basis ignored). Rates change: verify against your broker before relying on them.
"""
from pydantic import BaseModel, Field

PRESETS = {
    "zerodha_futures_2026": {
        "brokerage_per_order": 20.0, "brokerage_pct_cap": 0.0003, "stt_sell_pct": 0.0005,
        "exchange_txn_pct": 0.0000183, "sebi_per_crore": 10.0, "stamp_buy_pct": 0.00002,
        "gst_pct": 0.18,
        "_source": "https://zerodha.com/charges/ (read 29 Nov 2026)"},
    "zero": {"brokerage_per_order": 0.0, "brokerage_pct_cap": 0.0, "stt_sell_pct": 0.0,
             "exchange_txn_pct": 0.0, "sebi_per_crore": 0.0, "stamp_buy_pct": 0.0,
             "gst_pct": 0.0},
}


class CostConfig(BaseModel):
    preset: str = "zerodha_futures_2026"
    slippage_bps: float = Field(1.0, ge=0, description="adverse slippage per market fill")
    slippage_points: float = Field(0.0, ge=0)
    brokerage_per_order: float | None = Field(None, ge=0)
    brokerage_pct_cap: float | None = Field(None, ge=0)
    stt_sell_pct: float | None = Field(None, ge=0)
    exchange_txn_pct: float | None = Field(None, ge=0)
    sebi_per_crore: float | None = Field(None, ge=0)
    stamp_buy_pct: float | None = Field(None, ge=0)
    gst_pct: float | None = Field(None, ge=0)

    def rates(self) -> dict:
        if self.preset not in PRESETS:
            raise ValueError(f"unknown cost preset {self.preset}")
        base = {k: v for k, v in PRESETS[self.preset].items() if not k.startswith("_")}
        overrides = {k: v for k, v in self.model_dump().items() if k in base and v is not None}
        return {**base, **overrides}


def slip(price: float, side: int, cfg: CostConfig) -> float:
    """Adverse fill: side +1 buys higher, -1 sells lower."""
    return price + side * (price * cfg.slippage_bps / 10_000 + cfg.slippage_points)


def charges(side: int, price: float, quantity: float, cfg: CostConfig) -> dict:
    r = cfg.rates()
    turnover = abs(price * quantity)
    brokerage = r["brokerage_per_order"]
    if r["brokerage_pct_cap"]:
        brokerage = min(brokerage, turnover * r["brokerage_pct_cap"])
    exchange = turnover * r["exchange_txn_pct"]
    sebi = turnover * r["sebi_per_crore"] / 1e7
    out = {"brokerage": brokerage, "exchange": exchange, "sebi": sebi,
           "stt": turnover * r["stt_sell_pct"] if side < 0 else 0.0,
           "stamp": turnover * r["stamp_buy_pct"] if side > 0 else 0.0,
           "gst": (brokerage + exchange + sebi) * r["gst_pct"]}
    out["total"] = sum(out.values())
    return out
